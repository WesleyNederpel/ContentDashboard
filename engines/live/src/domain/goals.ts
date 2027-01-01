import type { DonationMark, Store } from '../db/store.ts';

/** Stored in the settings table under 'goals'. Money in cents. */
export interface GoalsSettings {
  /** collected = base + every donation stored after the mark. */
  donation: { enabled: boolean; title: string; target: number; base: number } & DonationMark;
  /** count = Twitch's subscriber total + offset. */
  subs: { enabled: boolean; title: string; target: number; offset: number };
}

/** What the panel reads and writes. On write, `current` is only sent when the streamer changed it. */
export interface GoalView {
  enabled: boolean;
  title: string;
  target: number;
  current: number | null;
}
export interface GoalsView {
  donation: GoalView;
  subs: GoalView;
}

const KEY = 'goals';
export const MAX_TITLE = 24;
const MAX_CENTS = 100_000_000;
const MAX_SUBS = 1_000_000;

export const DEFAULT_GOALS: GoalsSettings = {
  donation: { enabled: false, title: '', target: 0, base: 0, afterEventId: 0, afterOfflineId: 0 },
  subs: { enabled: false, title: '', target: 0, offset: 0 },
};

export function loadGoals(store: Store): GoalsSettings {
  const saved = store.getSetting<Partial<GoalsSettings>>(KEY);
  return {
    donation: { ...DEFAULT_GOALS.donation, ...saved?.donation },
    subs: { ...DEFAULT_GOALS.subs, ...saved?.subs },
  };
}

export function describeGoals(store: Store, g: GoalsSettings, subTotal: number | null): GoalsView {
  return {
    donation: {
      enabled: g.donation.enabled,
      title: g.donation.title,
      target: g.donation.target,
      current: Math.max(0, g.donation.base + store.donatedAfter(g.donation)),
    },
    subs: {
      enabled: g.subs.enabled,
      title: g.subs.title,
      target: g.subs.target,
      current: subTotal === null ? null : Math.max(0, subTotal + g.subs.offset),
    },
  };
}

interface Parsed {
  enabled: boolean;
  title: string;
  target: number;
  current: number | undefined;
}

function parseGoal(raw: unknown, label: string, max: number, errors: string[]): Parsed | null {
  const o = typeof raw === 'object' && raw !== null ? (raw as Record<string, unknown>) : {};
  const before = errors.length;
  const title = typeof o.title === 'string' ? o.title.trim() : '';
  const whole = (v: unknown): v is number => typeof v === 'number' && Number.isInteger(v) && v >= 0 && v <= max;
  if (typeof o.enabled !== 'boolean') errors.push(`${label}: on or off is missing.`);
  if ([...title].length > MAX_TITLE) errors.push(`${label}: the name can have at most ${MAX_TITLE} characters.`);
  if (o.enabled === true && title === '') errors.push(`${label}: fill in a name.`);
  if (!whole(o.target) || (o.enabled === true && o.target === 0)) errors.push(`${label}: fill in a valid target.`);
  if (o.current !== undefined && !whole(o.current)) errors.push(`${label}: the current amount is not valid.`);
  if (errors.length > before) return null;
  return { enabled: o.enabled as boolean, title, target: o.target as number, current: o.current as number | undefined };
}

/** Validates and stores what the panel sent. A sent `current` becomes the new starting point. */
export function applyGoals(store: Store, input: unknown, subTotal: number | null): { ok: true } | { ok: false; errors: string[] } {
  const o = typeof input === 'object' && input !== null ? (input as Record<string, unknown>) : {};
  const errors: string[] = [];
  const donation = parseGoal(o.donation, 'Donation goal', MAX_CENTS, errors);
  const subs = parseGoal(o.subs, 'Sub goal', MAX_SUBS, errors);
  if (subs?.current !== undefined && subTotal === null) {
    errors.push('Sub goal: the current count can only be changed once Twitch has sent the number of subs.');
  }
  if (!donation || !subs || errors.length > 0) return { ok: false, errors };

  const old = loadGoals(store);
  const next: GoalsSettings = {
    donation: {
      enabled: donation.enabled,
      title: donation.title,
      target: donation.target,
      ...(donation.current === undefined
        ? {
            base: old.donation.base,
            afterEventId: old.donation.afterEventId,
            afterOfflineId: old.donation.afterOfflineId,
          }
        : { base: donation.current, ...store.donationMark() }),
    },
    subs: {
      enabled: subs.enabled,
      title: subs.title,
      target: subs.target,
      offset: subs.current === undefined || subTotal === null ? old.subs.offset : subs.current - subTotal,
    },
  };
  store.putSetting(KEY, next);
  return { ok: true };
}
