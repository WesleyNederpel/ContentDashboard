import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Store } from '../../src/db/store.ts';
import { SessionManager } from '../../src/domain/sessions.ts';
import { buildCredits, selectSnapshotSession } from '../../src/domain/snapshot.ts';
import { loadSettings } from '../../src/domain/settings.ts';
import { isRealDataDir, seedDemo } from '../../scripts/seed-demo-lib.ts';

const APPDATA = String.raw`C:\Users\streamer\AppData\Roaming`;

test('isRealDataDir recognises the real data directory, case-insensitive and normalized', { skip: process.platform !== 'win32' }, () => {
  for (const dir of [
    String.raw`C:\Users\streamer\AppData\Roaming\stream-end-credits`,
    String.raw`c:\users\STREAMER\appdata\roaming\Stream-End-Credits` + '\\',
    'C:/Users/streamer/AppData/Roaming/stream-end-credits/',
    String.raw`C:\Users\streamer\AppData\Roaming\x\..\stream-end-credits`,
  ]) {
    assert.equal(isRealDataDir(dir, APPDATA), true, dir);
  }
  assert.equal(isRealDataDir(String.raw`C:\Temp\credits-demo`, APPDATA), false);
  assert.equal(isRealDataDir(String.raw`C:\Users\streamer\AppData\Roaming\stream-end-credits-demo`, APPDATA), false);
  assert.equal(isRealDataDir(String.raw`C:\Users\streamer\AppData\Roaming\stream-end-credits`, undefined), false);
});

test('seedDemo leaves a closed session that the overlay still shows but a stream.online never continues', () => {
  const store = Store.open(':memory:');
  try {
    const now = new Date('2026-11-18T22:00:00Z');
    const id = seedDemo(store, now);
    const session = store.getSession(id)!;
    assert.notEqual(session.endedAt, null);
    assert.ok(session.endedAt! <= now);
    assert.equal(store.getOpenSession(), null);

    // /overlay?start=load uses the recent-closed-session fallback.
    const shown = selectSnapshotSession(store, new Date(now.getTime() + 60_000));
    assert.equal(shown?.id, id);
    const credits = buildCredits({
      session: shown,
      chat: store.chatCounts(id),
      events: store.events(id),
      settings: loadSettings(store),
      ownLogin: 'eigenkanaal',
      now,
    });
    assert.equal(credits.sessionId, id);
    assert.ok(credits.sections.length > 2, 'demo has sections besides opening and closing');

    // A real stream going live right after seeding gets its own session.
    const real = new SessionManager(store).onStreamOnline(new Date(now.getTime() + 60_000), now);
    assert.notEqual(real, id);
  } finally {
    store.close();
  }
});
