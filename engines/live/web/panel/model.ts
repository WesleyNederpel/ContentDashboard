import { normalizeLogin, type FIELD_LABELS, type SectionKey } from '../../src/domain/settings.ts';
import type { PlayFailure } from '../../src/server/play.ts';
import type { AppStatus } from '../../src/status.ts';
import type { DonoLinkInfo, DonoLinkState } from '../../src/donolink/link.ts';
import type { SessionOrigin } from '../../src/domain/types.ts';
import type { SessionSummary } from '../../src/domain/summary.ts';

export const TABS = ['status', 'credits', 'vormgeving', 'doelen', 'gegevens', 'testen'] as const;
export type TabId = (typeof TABS)[number];

export const TAB_LABELS: Record<TabId, string> = {
  status: 'Status',
  credits: 'Credits',
  vormgeving: 'Style',
  doelen: 'Goals',
  gegevens: 'Data',
  testen: 'Test',
};

/** Hash such as `#vormgeving` to a tab id; anything unknown falls back to the Status tab. */
export function tabFromHash(hash: string): TabId {
  const name = hash.replace(/^#/, '');
  return (TABS as readonly string[]).includes(name) ? (name as TabId) : 'status';
}

const TWITCH: Record<AppStatus['twitch'], string> = {
  connected: 'Connected',
  connecting: 'Connecting...',
  needs_login: 'Needs reconnecting',
  not_configured: 'Not set up',
  error: 'Error (see logs)',
};

const YOUTUBE: Record<AppStatus['youtube'], string> = {
  connected: 'Live chat connected',
  idle: 'Linked, not live',
  needs_login: 'Needs reconnecting',
  not_configured: 'Not set up',
  error: 'Error (see logs)',
};

export function twitchLabel(s: AppStatus['twitch']): string {
  return TWITCH[s];
}

/** Detail line under the Twitch status row; hints at re-linking when the followers scope is missing. */
export function twitchDetail(login: string | null, state: AppStatus['twitch'], followersScope: boolean): string | null {
  if (!login) return null;
  const base = `Logged in as ${login}`;
  return state === 'connected' && !followersScope ? `${base}. Reconnect to get New followers.` : base;
}

export function youtubeLabel(s: AppStatus['youtube']): string {
  return YOUTUBE[s];
}

/** `Connect` when there is no login yet, otherwise `Reconnect`. */
export function connectLabel(s: AppStatus['twitch'] | AppStatus['youtube']): 'Connect' | 'Reconnect' {
  return s === 'not_configured' || s === 'needs_login' ? 'Connect' : 'Reconnect';
}

const PARTS = new Intl.DateTimeFormat('nl-NL', {
  timeZone: 'Europe/Amsterdam',
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

/**
 * `do 19 nov 21:36`. Independent of the machine's locale and timezone. Built from parts so the
 * comma Intl puts before the time (and any abbreviation dots) never show up. An invalid date is returned as given.
 */
export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const p: Record<string, string> = {};
  for (const part of PARTS.formatToParts(date)) p[part.type] = part.value.replace(/\./g, '');
  return `${p.weekday} ${p.day} ${p.month} ${p.hour}:${p.minute}`;
}

/** A new array with the item at `from` moved to `to`. Out-of-range or non-integer indexes return a copy unchanged. */
export function moveItem<T>(list: readonly T[], from: number, to: number): T[] {
  const out = [...list];
  const ok = (i: number): boolean => Number.isInteger(i) && i >= 0 && i < list.length;
  if (!ok(from) || !ok(to) || from === to) return out;
  const [item] = out.splice(from, 1);
  out.splice(to, 0, item!);
  return out;
}

/** Textarea text (one per line, commas also split) to normalized logins: no empties, no duplicates, order kept. */
export function parseExcluded(text: string): string[] {
  const out: string[] = [];
  for (const part of text.split(/[\r\n,]+/)) {
    const login = normalizeLogin(part);
    if (login !== '' && !out.includes(login)) out.push(login);
  }
  return out;
}

/** The settings' own section names are Dutch (the server's messages use them); the panel shows these. */
const SECTION_LABELS_EN: Record<SectionKey, string> = {
  chatters: 'Most active chatters',
  followers: 'New followers',
  subs: 'Newest subs',
  giftsubs: 'Gift sub supporters',
  bits: 'Bit donors',
  donations: 'Donors (DonoLink)',
};

export function sectionLabel(key: SectionKey): string {
  return SECTION_LABELS_EN[key];
}

const FIELD_LABELS_EN: Record<keyof typeof FIELD_LABELS, string> = {
  openingTitle: 'Opening title',
  openingSubtitle: 'Opening subtitle',
  closingTitle: 'Closing title',
  closingSubtitle: 'Closing subtitle',
  accent: 'Accent colour',
  speedPxPerSec: 'Scroll speed',
  widthPct: 'Column width',
  side: 'Side of the screen',
  backdropOpacity: 'Background darkness',
  sectionGapPx: 'Space between sections',
  includeGiftedInSubs: 'Include gift sub recipients in the Subs list',
  extraExcluded: 'Extra excluded accounts',
};

export function fieldLabel(key: keyof typeof FIELD_LABELS): string {
  return FIELD_LABELS_EN[key];
}

export const OVERLAY_WIDTH = 1920;
export const OVERLAY_HEIGHT = 1080;

/** Scale that fits the 1920 wide overlay into a container of the given width. Never below 0.1. */
export function previewScale(containerWidth: number): number {
  return Math.max(0.1, containerWidth / OVERLAY_WIDTH);
}

const ORIGINS: Record<SessionOrigin, string> = {
  stream_online: 'Stream',
  implicit: 'Automatic (before live)',
  manual: 'Manual',
  test: 'Test',
};

export function originLabel(o: SessionOrigin): string {
  return ORIGINS[o];
}

const NUMBER = new Intl.NumberFormat('nl-NL');
const CLOCK = new Intl.DateTimeFormat('nl-NL', {
  timeZone: 'Europe/Amsterdam',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});
const DAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Amsterdam' });

/** `do 19 nov 20:00 - 23:41 · 37 chatters · 4 Subs · 10 Giftsubs · 5.300 Bits`; an open session ends with `now`. */
export function sessionLine(s: SessionSummary): string {
  let end = 'now';
  if (s.endedAt !== null) {
    const started = new Date(s.startedAt);
    const ended = new Date(s.endedAt);
    const sameDay = !Number.isNaN(started.getTime()) && !Number.isNaN(ended.getTime()) && DAY.format(started) === DAY.format(ended);
    end = sameDay ? CLOCK.format(ended) : formatDateTime(s.endedAt);
  }
  const n = (v: number): string => NUMBER.format(v);
  return [
    `${formatDateTime(s.startedAt)} - ${end}`,
    `${n(s.chatters)} chatters`,
    `${n(s.subs)} Subs`,
    `${n(s.giftsubs)} Giftsubs`,
    `${n(s.bits)} Bits`,
  ].join(' · ');
}

/** Result text of "Speel af in OBS": the server's own message on failure. */
export function playMessage(r: { ok: boolean; reason?: PlayFailure; message?: string }): string {
  if (r.ok) return 'The test credits are now playing in OBS.';
  return r.message || 'Playing failed.';
}

const DATE_PARTS = new Intl.DateTimeFormat('nl-NL', {
  timeZone: 'Europe/Amsterdam',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
});

/** `6 dec 2026`. Same approach as formatDateTime: built from parts, dots stripped. An invalid date is returned as given. */
export function formatDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const p: Record<string, string> = {};
  for (const part of DATE_PARTS.formatToParts(date)) p[part.type] = part.value.replace(/\./g, '');
  return `${p.day} ${p.month} ${p.year}`;
}

export function donolinkDot(s: DonoLinkState): 'ok' | 'warn' | 'bad' | 'off' {
  if (s === 'connected') return 'ok';
  if (s === 'expiring' || s === 'checking') return 'warn';
  if (s === 'not_configured') return 'off';
  return 'bad';
}

/** States where the key form shows: no usable key yet, or one that a new key should replace (saving replaces it in one step). */
const NEEDS_KEY: readonly DonoLinkState[] = ['not_configured', 'invalid_key', 'missing_scopes', 'expiring'];

export function donolinkShowsKeyForm(s: DonoLinkState): boolean {
  return NEEDS_KEY.includes(s);
}

export function donolinkLabel(s: DonoLinkState, info: DonoLinkInfo | null): string {
  switch (s) {
    case 'not_configured':
      return 'Not set up';
    case 'checking':
      return 'Checking';
    case 'connected':
      return info?.name ? `Linked as ${info.name}` : 'Linked';
    case 'expiring': {
      const days = info?.daysLeft;
      if (days === null || days === undefined) return 'Key expires soon';
      if (days <= 0) return 'Key expires today';
      return `Key expires in ${days} ${days === 1 ? 'day' : 'days'}`;
    }
    case 'missing_scopes':
      return `Key is missing permissions: ${(info?.missingScopes ?? []).join(', ')}`;
    case 'invalid_key':
      return 'Key invalid or expired';
    case 'error':
      return 'DonoLink unreachable';
  }
}

/** Detail line under the DonoLink row: the key prefix (never the key; the server already ends it with an ellipsis) and its expiry date. */
export function donolinkDetail(info: DonoLinkInfo | null): string | null {
  if (!info?.keyPrefix) return null;
  const base = `Key ${info.keyPrefix}`;
  return info.expiresAt ? `${base} expires on ${formatDate(info.expiresAt)}` : base;
}

/** Note under the Donateurs section row on the Credits tab; null when DonoLink is usable or its state is unknown. */
export function donationsNote(s: DonoLinkState | null): string | null {
  return s === 'not_configured' ? 'Only works once DonoLink is linked (Status).' : null;
}

/** Euros as typed ('2.500', '12,50', '12.5') to cents; NaN when it is not an amount. */
export function parseEuros(text: string): number {
  const s = text.replace(/[€\s]/g, '');
  const m = /^(\d{1,3}(?:\.\d{3})+|\d+)(?:[.,](\d{1,2}))?$/.exec(s);
  if (!m) return Number.NaN;
  return Number(m[1]!.replaceAll('.', '')) * 100 + Number((m[2] ?? '').padEnd(2, '0'));
}
