import type { Logger } from '../log.ts';
import { OPTIONAL_SCOPES, type TwitchAuth } from './auth.ts';

const TIMEOUT_MS = 5000;

export interface HelixDeps {
  auth: Pick<TwitchAuth, 'accessToken' | 'clientId' | 'userId' | 'hasScope'>;
  fetch: typeof fetch;
  log: Logger;
  helixUrl: string;
  timeoutMs?: number;
}

/** GET one Helix page for the own channel; null on any failure. Never throws. */
async function get(deps: HelixDeps, path: string, scope?: string): Promise<Record<string, unknown> | null> {
  const { auth, log } = deps;
  if (!auth.clientId || !auth.userId) return null;
  try {
    const token = await auth.accessToken();
    // Checked after accessToken(): recovering from an error state refreshes the scopes.
    if (scope !== undefined && !auth.hasScope(scope as (typeof OPTIONAL_SCOPES)[number])) return null;
    const res = await deps.fetch(`${deps.helixUrl}/${path}?broadcaster_id=${encodeURIComponent(auth.userId)}&first=1`, {
      headers: { authorization: `Bearer ${token}`, 'client-id': auth.clientId },
      signal: AbortSignal.timeout(deps.timeoutMs ?? TIMEOUT_MS),
    });
    if (!res.ok) {
      log.warn('channel stats: request failed', { path, status: res.status });
      return null;
    }
    const body: unknown = await res.json();
    return typeof body === 'object' && body !== null ? (body as Record<string, unknown>) : null;
  } catch (e) {
    log.warn('channel stats: request failed', { path, error: e instanceof Error ? e.name : 'unknown' });
    return null;
  }
}

/** Display name of the newest follower (Helix lists newest first); null when unknown. */
export async function fetchLatestFollower(deps: HelixDeps): Promise<string | null> {
  const body = await get(deps, 'channels/followers', OPTIONAL_SCOPES[0]);
  const first = Array.isArray(body?.data) ? (body.data[0] as { user_name?: unknown } | undefined) : undefined;
  return typeof first?.user_name === 'string' && first.user_name !== '' ? first.user_name : null;
}

/** Number of current subscribers according to Twitch; null when unknown. */
export async function fetchSubTotal(deps: HelixDeps): Promise<number | null> {
  const total = (await get(deps, 'subscriptions'))?.total;
  return typeof total === 'number' && Number.isInteger(total) && total >= 0 ? total : null;
}
