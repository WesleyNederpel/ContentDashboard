import { join, resolve } from 'node:path';
import type { Store } from '../src/db/store.ts';
import { REOPEN_WINDOW_MS } from '../src/domain/sessions.ts';
import { fillDemoData } from '../src/domain/testdata.ts';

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
  const id = store.openSession('manual', new Date(end.getTime() - 180 * 60_000));
  fillDemoData(store, id, end);
  // Closed, so a real stream never continues counting into the demo session.
  store.closeSession(id, end);
  return id;
}
