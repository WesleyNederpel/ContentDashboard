import type { Store } from '../db/store.ts';
import type { Follower, Person } from './types.ts';

const LONG = 'Maximiliaan_De_Grote_Streamfan_NL_2024'.padEnd(40, 'x').slice(0, 40); // exactly 40 characters
const EMOJI = 'Vuurvlieg \u{1F525}\u{1F680}\u{1F389}';

/** Writes fictitious demo data (chat, subs, giftsubs, Bits) into a session. `end` is the last moment of the stream. */
export function fillDemoData(store: Store, sessionId: number, end: Date): void {
  const id = sessionId;
  const at = (minutesAgo: number) => new Date(end.getTime() - minutesAgo * 60_000);
  const person = (name: string): Person => ({ id: `demo-${name}`, login: name.toLowerCase(), name });

  const chatters: Array<[string, number]> = [
    [LONG, 240],
    [EMOJI, 198],
    ['GebruikerC', 120],
    ['PixelPaula', 87],
    ['NachtUil', 64],
    ['Zeemeermin', 30],
    ['Laatste', 5],
  ];
  for (const [name, count] of chatters) {
    for (let i = 0; i < count; i++) store.incrementChat(id, person(name), at(150 - (i % 100)));
  }

  let n = 0;
  function ev(
    type: 'sub' | 'resub' | 'giftsub' | 'cheer',
    name: string | null,
    amount: number,
    minutesAgo: number,
    gifted = false,
  ): void {
    store.insertEvent({
      sessionId: id,
      source: 'twitch',
      externalId: `demo-${++n}`,
      type,
      user: name ? person(name) : null,
      amount,
      currency: null,
      occurredAt: at(minutesAgo),
      gifted,
      raw: {},
    });
  }

  ev('sub', 'NieuweSub', 1, 10);
  ev('resub', 'TrouweFan', 14, 30);
  ev('sub', EMOJI, 1, 50);
  ev('resub', LONG, 6, 70);
  ev('sub', 'PixelPaula', 1, 90);
  ev('giftsub', 'GulleGijs', 10, 20);
  ev('giftsub', null, 5, 40);
  ev('giftsub', 'Sinterklaas', 3, 60);
  ev('cheer', 'BitsBaas', 5000, 15);
  ev('cheer', EMOJI, 1200, 35);
  ev('cheer', null, 300, 55);
  // A gifted sub (the receiver) and two Bits donors on an equal total (tie).
  ev('sub', 'GeschonkenSub', 1, 25, true);
  ev('cheer', 'GelijkA', 800, 45);
  ev('cheer', 'GelijkB', 800, 65);

  // DonoLink donations (cents, EUR): one anonymous and one fully refunded (drops out of the ranking).
  let d = 0;
  function don(name: string | null, cents: number, minutesAgo: number, refundedCents = 0): void {
    store.insertEvent({
      sessionId: id,
      source: 'donolink',
      externalId: `demo-don-${++d}`,
      type: 'donation',
      user: name ? { id: `donolink:${name.toLowerCase()}`, login: name.toLowerCase(), name } : null,
      amount: cents,
      refundedCents,
      currency: 'EUR',
      occurredAt: at(minutesAgo),
      raw: {},
    });
  }
  don('DonateurDirk', 2500, 22);
  don(LONG, 1000, 42);
  don(null, 500, 52);
  don('TerugbetaaldeTom', 1500, 62, 1500);
}

/** A fresh, closed test session (is_test) with demo data. It never shows up as a real or listed session. */
export function createTestSession(store: Store, now: Date): number {
  // One transaction: far faster than ~760 autocommits, and a crash midway leaves no half-filled open test session.
  return store.transaction(() => {
    const id = store.openSession('test', new Date(now.getTime() - 180 * 60_000), true);
    fillDemoData(store, id, now);
    store.closeSession(id, now);
    return id;
  });
}

/** Fictitious followers inside the demo session (the last 180 minutes before `end`), at distinct minutes. */
export function demoFollowers(end: Date): Follower[] {
  const make = (name: string, minutesAgo: number): Follower => ({
    userId: `demo-follow-${name}`,
    login: name.toLowerCase(),
    name,
    followedAt: new Date(end.getTime() - minutesAgo * 60_000),
  });
  return [
    make('NieuweVolger', 12),
    make(EMOJI, 33),
    make('KijkerKees', 58),
    make(LONG, 84),
    make('StilleMeelezer', 121),
  ];
}
