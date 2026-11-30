import type { Store } from '../db/store.ts';
import {
  bitsDetail,
  chatDetail,
  formatEuro,
  GIFTED_SUB_DETAIL,
  giftsubDetail,
  NEW_SUB_DETAIL,
  resubDetail,
} from '../shared/format.ts';
import { DEFAULT_BOTS, type CreditsSettings, type CreditsStyle, type SectionKey } from './settings.ts';
import type { ChatCountRow, EventRow, Follower, PaidType, SessionRow } from './types.ts';

export interface CreditsRow {
  rank?: number;
  name: string;
  detail: string;
}
export type CreditsSection =
  | { key: 'opening' | 'closing'; title: string; subtitle: string }
  | { key: SectionKey; title: string; rows: CreditsRow[] };
export interface CreditsPayload {
  sessionId: number | null;
  generatedAt: string;
  isTest: boolean;
  sections: CreditsSection[];
  style: CreditsStyle;
}

const RECENT_MS = 2 * 60 * 60 * 1000;
const ANONYMOUS = 'Anoniem';

export function selectSnapshotSession(store: Store, now: Date): SessionRow | null {
  const open = store.getOpenSession();
  if (open && !open.isTest) return open;
  const last = store.getLastClosedSession('implicit');
  if (last && !last.isTest && last.origin !== 'implicit' && last.endedAt && last.endedAt.getTime() > now.getTime() - RECENT_MS) {
    return last;
  }
  return null;
}

interface Entry {
  name: string;
  total: number;
  /** Time at which this entry last gained; earlier = reached the total first. */
  at: number;
}

function rank(entries: Iterable<Entry>, limit: number, detail: (total: number) => string): CreditsRow[] {
  return [...entries]
    .sort((a, b) => b.total - a.total || a.at - b.at || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))
    .slice(0, Math.max(0, limit))
    .map((e, i) => ({ rank: i + 1, name: e.name, detail: detail(e.total) }));
}

/** Sums events per key; later events (input is time-ordered) supply the display name. */
function sumBy(
  events: EventRow[],
  keyOf: (e: EventRow) => string,
  amountOf: (e: EventRow) => number,
): Map<string, Entry> {
  const map = new Map<string, Entry>();
  for (const e of events) {
    const key = keyOf(e);
    const prev = map.get(key);
    const name = e.user?.name ?? ANONYMOUS;
    const at = Math.max(prev?.at ?? -Infinity, e.occurredAt.getTime());
    map.set(key, { name, total: (prev?.total ?? 0) + amountOf(e), at });
  }
  return map;
}

export function buildCredits(input: {
  session: SessionRow | null;
  chat: ChatCountRow[];
  events: EventRow[];
  followers?: Follower[];
  settings: CreditsSettings;
  ownLogin: string;
  now: Date;
}): CreditsPayload {
  const { session, settings, now } = input;
  const own = input.ownLogin.toLowerCase();
  const botLogins = new Set([...DEFAULT_BOTS, ...settings.extraExcluded].map((l) => l.toLowerCase()));

  const events = input.events
    .filter((e) => e.user?.login.toLowerCase() !== own)
    .sort((a, b) => a.occurredAt.getTime() - b.occurredAt.getTime());
  const ofType = (...types: PaidType[]) => events.filter((e) => types.includes(e.type));
  const userKey = (e: EventRow) => (e.user ? `u:${e.user.id}` : 'anon');

  const sections: CreditsSection[] = [
    { key: 'opening', title: settings.openingTitle, subtitle: settings.openingSubtitle },
  ];

  for (const setting of settings.sections) {
    if (!setting.enabled) continue;
    let rows: CreditsRow[] = [];
    switch (setting.key) {
      case 'chatters': {
        const entries = input.chat
          .filter((c) => {
            const login = c.login.toLowerCase();
            return login !== own && !botLogins.has(login);
          })
          .map((c) => ({ name: c.name, total: c.count, at: c.lastAt.getTime() }));
        rows = rank(entries, setting.limit, chatDetail);
        break;
      }
      case 'followers': {
        // Every follower is shown: the stored limit is meaningless here.
        rows = (input.followers ?? [])
          .filter((f) => {
            const login = f.login.toLowerCase();
            return login !== own && !botLogins.has(login);
          })
          .sort((a, b) => b.followedAt.getTime() - a.followedAt.getTime() || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))
          .map((f) => ({ name: f.name, detail: '' }));
        break;
      }
      case 'subs': {
        const latest = new Map<string, EventRow>();
        for (const e of ofType('sub', 'resub')) {
          if (e.gifted && !settings.includeGiftedInSubs) continue;
          if (e.user) latest.set(e.user.id, e);
        }
        rows = [...latest.values()]
          .sort((a, b) => b.occurredAt.getTime() - a.occurredAt.getTime() || (a.user!.name < b.user!.name ? -1 : 1))
          .slice(0, Math.max(0, setting.limit))
          .map((e) => ({
            name: e.user!.name,
            detail: e.gifted ? GIFTED_SUB_DETAIL : e.type === 'sub' ? NEW_SUB_DETAIL : resubDetail(e.amount),
          }));
        break;
      }
      case 'giftsubs':
        rows = rank(sumBy(ofType('giftsub'), userKey, (e) => e.amount).values(), setting.limit, giftsubDetail);
        break;
      case 'bits':
        rows = rank(sumBy(ofType('cheer'), userKey, (e) => e.amount).values(), setting.limit, bitsDetail);
        break;
      case 'donations': {
        const byName = sumBy(
          ofType('donation'),
          (e) => (e.user ? `n:${e.user.name.toLowerCase()}` : 'anon'),
          (e) => e.amount - e.refundedCents,
        );
        rows = rank(
          [...byName.values()].filter((e) => e.total > 0),
          setting.limit,
          formatEuro,
        );
        break;
      }
    }
    if (rows.length > 0) sections.push({ key: setting.key, title: setting.title, rows });
  }

  sections.push({ key: 'closing', title: settings.closingTitle, subtitle: settings.closingSubtitle });

  return {
    sessionId: session?.id ?? null,
    generatedAt: now.toISOString(),
    isTest: session?.isTest ?? false,
    sections,
    style: {
      accent: settings.accent,
      speedPxPerSec: settings.speedPxPerSec,
      widthPct: settings.widthPct,
      side: settings.side,
      backdropOpacity: settings.backdropOpacity,
      sectionGapPx: settings.sectionGapPx,
    },
  };
}
