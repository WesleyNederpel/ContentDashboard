import { join, resolve } from 'node:path';
import type { Store } from '../src/db/store.ts';
import { REOPEN_WINDOW_MS } from '../src/domain/sessions.ts';
import type { Person } from '../src/domain/types.ts';

function normalized(dir: string): string {
  return resolve(dir).replace(/[\\/]+$/, '').toLowerCase();
}

/** True when dataDir is the real data directory (%APPDATA%\stream-end-credits). */
export function isRealDataDir(dataDir: string, appData: string | undefined): boolean {
  if (!appData) return false;
  return normalized(dataDir) === normalized(join(appData, 'stream-end-credits'));
}

/**
 * Writes a closed demo session with fictitious names and returns its id. It ends more than
 * REOPEN_WINDOW_MS before `now`, so a stream.online right after seeding can never reopen it, while the
 * overlay still shows it through the recent-closed-session fallback (2 hours).
 */
export function seedDemo(store: Store, now: Date): number {
  const end = new Date(now.getTime() - REOPEN_WINDOW_MS - 60_000);
  const at = (minutesAgo: number) => new Date(end.getTime() - minutesAgo * 60_000);
  const person = (name: string): Person => ({ id: `demo-${name}`, login: name.toLowerCase(), name });

  const LONG = 'Maximiliaan_De_Grote_Streamfan_NL_2024'.padEnd(40, 'x').slice(0, 40); // exactly 40 characters
  const EMOJI = 'Vuurvlieg \u{1F525}\u{1F680}\u{1F389}';

  const id = store.openSession('manual', at(180));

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
  function ev(type: 'sub' | 'resub' | 'giftsub' | 'cheer', name: string | null, amount: number, minutesAgo: number): void {
    store.insertEvent({
      sessionId: id,
      source: 'twitch',
      externalId: `demo-${++n}`,
      type,
      user: name ? person(name) : null,
      amount,
      currency: null,
      occurredAt: at(minutesAgo),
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

  // Closed, so a real stream never continues counting into the demo session.
  store.closeSession(id, end);
  return id;
}
