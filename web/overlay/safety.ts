import type { CreditsPayload } from '../../src/domain/snapshot.ts';
import { DEFAULT_SETTINGS } from '../../src/domain/settings.ts';

/** A test session may only be shown while OBS is known to be not streaming. */
export function mayShow(payload: CreditsPayload, obs: { streaming: boolean } | null): boolean {
  if (!payload.isTest) return true;
  return obs !== null && obs.streaming === false;
}

export function fallbackPayload(now: Date): CreditsPayload {
  const d = DEFAULT_SETTINGS;
  return {
    sessionId: null,
    generatedAt: now.toISOString(),
    isTest: false,
    sections: [
      { key: 'opening', title: d.openingTitle, subtitle: d.openingSubtitle },
      { key: 'closing', title: d.closingTitle, subtitle: d.closingSubtitle },
    ],
    style: { accent: d.accent, speedPxPerSec: d.speedPxPerSec, widthPct: d.widthPct },
  };
}

/** Fetches the credits; on timeout, network error, non-2xx or invalid JSON returns the fallback. */
export async function fetchCredits(fetchFn: typeof fetch, timeoutMs: number, now: () => Date): Promise<CreditsPayload> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      controller.abort();
      reject(new Error('timeout'));
    }, timeoutMs);
  });
  try {
    const work = (async () => {
      const res = await fetchFn('/api/credits', { signal: controller.signal });
      if (!res.ok) throw new Error(`status ${res.status}`);
      return (await res.json()) as CreditsPayload;
    })();
    work.catch(() => {});
    return await Promise.race([work, timeout]);
  } catch {
    return fallbackPayload(now());
  } finally {
    clearTimeout(timer);
  }
}
