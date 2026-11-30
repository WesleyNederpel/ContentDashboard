import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Store } from '../../src/db/store.ts';
import { summarize } from '../../src/domain/summary.ts';

const T0 = new Date('2026-01-01T20:00:00.000Z');
const T1 = new Date('2026-01-01T21:00:00.000Z');
const a = { id: '1', login: 'a', name: 'A' };
const b = { id: '2', login: 'b', name: 'B' };

test('summarize counts chatters, messages, subs, giftsubs and bits', () => {
  const store = Store.open(':memory:');
  const sid = store.openSession('manual', T0);
  store.incrementChat(sid, a, T0);
  store.incrementChat(sid, a, T0);
  store.incrementChat(sid, b, T0);
  const ev = (externalId: string, type: 'sub' | 'resub' | 'giftsub' | 'cheer', amount: number, gifted = false) =>
    store.insertEvent({ sessionId: sid, source: 'twitch', externalId, type, user: a, amount, currency: null, occurredAt: T0, raw: {}, gifted });
  ev('e1', 'sub', 1);
  ev('e2', 'resub', 7);
  ev('e3', 'sub', 1, true);
  ev('e4', 'giftsub', 5);
  ev('e5', 'giftsub', 2);
  ev('e6', 'cheer', 100);
  ev('e7', 'cheer', 50);
  let session = store.getSession(sid)!;
  assert.deepEqual(summarize(store, session), {
    id: sid,
    startedAt: T0.toISOString(),
    endedAt: null,
    origin: 'manual',
    chatters: 2,
    messages: 3,
    subs: 2,
    giftsubs: 7,
    bits: 150,
  });
  store.closeSession(sid, T1);
  session = store.getSession(sid)!;
  assert.equal(summarize(store, session).endedAt, T1.toISOString());
  store.close();
});
