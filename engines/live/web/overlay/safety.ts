import type { CreditsPayload } from '../../src/domain/snapshot.ts';
import { DEFAULT_SETTINGS } from '../../src/domain/settings.ts';

/** A test session may only be shown while OBS is known to be not streaming. */
export function mayShow(payload: CreditsPayload, obs: { streaming: boolean } | null): boolean {
  if (!payload.isTest) return true;
  return obs !== null && obs.streaming === false;
}

export type PlayDecision = { ok: true } | { ok: false; reason: 'notActive' | 'busy' | 'streaming' };

/** Test credits only play when the source is live and OBS is known to be not streaming (unknown counts as streaming). */
export function decidePlay(sourceActive: boolean, obs: { streaming: boolean } | null, realRunActive = false): PlayDecision {
  // Order: notActive, then busy (real credits are running), then streaming / unknown status.
  if (!sourceActive) return { ok: false, reason: 'notActive' };
  if (realRunActive) return { ok: false, reason: 'busy' };
  if (obs === null || obs.streaming) return { ok: false, reason: 'streaming' };
  return { ok: true };
}

/**
 * Who may drive the preview iframe: the panel on the same origin (/paneel), or the app's Live screen,
 * whose file:// page posts with origin 'null' and is this frame's parent. Never any other frame.
 */
export function acceptsPreview(origin: string, isParent: boolean, ownOrigin: string): boolean {
  return origin === ownOrigin || (origin === 'null' && isParent);
}

/** The panel preview only works outside OBS: inside OBS a preview=1 source behaves as a normal overlay. */
export function previewAllowed(search: string, hasObsStudio: boolean): boolean {
  return !hasObsStudio && new URLSearchParams(search).get('preview') === '1';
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
    style: {
      accent: d.accent,
      speedPxPerSec: d.speedPxPerSec,
      widthPct: d.widthPct,
      side: d.side,
      backdropOpacity: d.backdropOpacity,
      sectionGapPx: d.sectionGapPx,
    },
  };
}

/** Fetches the credits; on timeout, network error, non-2xx or invalid JSON returns the fallback. */
export async function fetchCredits(fetchFn: typeof fetch, timeoutMs: number, now: () => Date, path = '/api/credits'): Promise<CreditsPayload> {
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
      const res = await fetchFn(path, { signal: controller.signal });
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

/**
 * Fetches the credits and the OBS status in parallel (so the whole load stays within `timeoutMs`
 * when the obs status is slow) and returns what may be shown; invalid or unsafe payloads become the fallback.
 */
export async function loadCredits(
  fetchFn: typeof fetch,
  getObs: () => Promise<{ streaming: boolean } | null>,
  timeoutMs: number,
  now: () => Date,
  path = '/api/credits',
): Promise<CreditsPayload> {
  const [p, obs] = await Promise.all([fetchCredits(fetchFn, timeoutMs, now, path), getObs().catch(() => null)]);
  if (!hasSections(p)) return fallbackPayload(now());
  return mayShow(p, obs) ? p : fallbackPayload(now());
}

/** The shape check shared by fetched and previewed payloads: it must carry a sections array. */
export function hasSections(data: unknown): data is CreditsPayload {
  return typeof data === 'object' && data !== null && Array.isArray((data as Partial<CreditsPayload>).sections);
}

export function safeSpeed(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : fallback;
}
