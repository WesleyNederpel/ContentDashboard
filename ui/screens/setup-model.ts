import type { SetupItem } from '../../shell/setup-check.ts';

export type Roles = { streams: boolean; clips: boolean };
export type SetupRow = {
  id: SetupItem['id'];
  label: string;
  state: SetupItem['state'];
  detail: string;
  action: 'install' | 'manual' | null;
  manualUrl?: string;
  muted: boolean;
};

/** `clips` role = this PC is the processor (the engine's own rule: names compared case-insensitively). */
export function clipsRole(processor: unknown, thisPc: unknown): boolean {
  const p = typeof processor === 'string' ? processor.trim().toUpperCase() : '';
  const me = typeof thisPc === 'string' ? thisPc.trim().toUpperCase() : '';
  return !!p && p === me;
}

export function setupRows(items: SetupItem[], roles: Roles): SetupRow[] {
  return items.map((i) => ({
    id: i.id,
    label: i.label,
    state: i.state,
    detail: roles.clips ? i.detail : `${i.detail} (only needed for clips)`,
    // Only a missing item has an action: checkSetup marks OK items installable too.
    action: i.state === 'missing' ? (i.installable ? 'install' : i.manualUrl ? 'manual' : null) : null,
    ...(i.manualUrl ? { manualUrl: i.manualUrl } : {}),
    muted: !roles.clips,
  }));
}

/** The error line under a failed install. A Whisper download that timed out resumes where it stopped. */
export function installFailureText(id: SetupItem['id'], error: string): string {
  return id === 'whisper' && error === 'timed out' ? 'timed out — press Install again to continue' : error;
}

/** The Home problem line; null when nothing is missing for the roles that are on. */
export function setupSummary(items: SetupItem[], roles: Roles): string | null {
  if (!roles.clips) return null;
  const n = items.filter((i) => i.state === 'missing').length;
  return n ? `${n} setup ${n === 1 ? 'item' : 'items'} missing for clips` : null;
}

/** Home's problem line from the last check; `clips` null = role unknown (clip engine down): every problem shows until it is known. */
export function setupLine(items: SetupItem[] | null, streams: boolean, clips: boolean | null): string | null {
  return items ? setupSummary(items, { streams, clips: clips ?? true }) : null;
}
