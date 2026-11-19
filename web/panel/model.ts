import type { AppStatus } from '../../src/status.ts';

export const TABS = ['status', 'credits', 'vormgeving', 'gegevens', 'testen'] as const;
export type TabId = (typeof TABS)[number];

export const TAB_LABELS: Record<TabId, string> = {
  status: 'Status',
  credits: 'Credits',
  vormgeving: 'Vormgeving',
  gegevens: 'Gegevens',
  testen: 'Testen',
};

/** Hash such as `#vormgeving` to a tab id; anything unknown falls back to the Status tab. */
export function tabFromHash(hash: string): TabId {
  const name = hash.replace(/^#/, '');
  return (TABS as readonly string[]).includes(name) ? (name as TabId) : 'status';
}

const TWITCH: Record<AppStatus['twitch'], string> = {
  connected: 'Verbonden',
  connecting: 'Verbinden...',
  needs_login: 'Opnieuw koppelen nodig',
  not_configured: 'Niet ingesteld',
  error: 'Fout (zie logs)',
};

const YOUTUBE: Record<AppStatus['youtube'], string> = {
  connected: 'Live chat verbonden',
  idle: 'Gekoppeld, niet live',
  needs_login: 'Opnieuw koppelen nodig',
  not_configured: 'Niet ingesteld',
  error: 'Fout (zie logs)',
};

export function twitchLabel(s: AppStatus['twitch']): string {
  return TWITCH[s];
}

export function youtubeLabel(s: AppStatus['youtube']): string {
  return YOUTUBE[s];
}

/** `Koppelen` when there is no login yet, otherwise `Opnieuw koppelen`. */
export function connectLabel(s: AppStatus['twitch'] | AppStatus['youtube']): 'Koppelen' | 'Opnieuw koppelen' {
  return s === 'not_configured' || s === 'needs_login' ? 'Koppelen' : 'Opnieuw koppelen';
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
