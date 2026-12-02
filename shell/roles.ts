import type { AppSettings } from './settings.ts';

/** The streams role is on unless this PC's settings switched it off. */
export const streamsOn = (s: AppSettings): boolean => s.streams !== false;

export interface StreamsRoleDeps {
  isLiveRunning(): boolean;
  liveIdle(): Promise<{ busy: boolean; reason?: string }>;
  start(): void;
  stop(): Promise<void>;
}

/** Applies the streams role to the live engine. Off never stops the engine while a stream is live (or the probe fails): the caller retries later. */
export async function applyStreamsRole(on: boolean, deps: StreamsRoleDeps): Promise<{ applied: true } | { applied: false; reason: 'live' }> {
  if (on) {
    if (!deps.isLiveRunning()) deps.start();
    return { applied: true };
  }
  if (!deps.isLiveRunning()) return { applied: true };
  let busy = true;
  try {
    busy = (await deps.liveIdle()).busy;
  } catch {
    // an unreadable status counts as live
  }
  if (busy) return { applied: false, reason: 'live' };
  await deps.stop();
  return { applied: true };
}

export interface StreamsRetryDeps {
  /** The saved flag still says off (`readSettings(...).streams === false`). */
  savedOff(): boolean;
  apply(): Promise<{ applied: boolean }>;
  stopRetrying(): void;
}

/** One tick of the 5-minute switch-off retry: re-reads the saved flag first, so a switch back on in between stops it. */
export async function retryStreamsOff(deps: StreamsRetryDeps): Promise<'cancelled' | 'applied' | 'waiting'> {
  if (!deps.savedOff()) {
    deps.stopRetrying();
    return 'cancelled';
  }
  const r = await deps.apply();
  if (!r.applied) return 'waiting';
  deps.stopRetrying();
  return 'applied';
}
