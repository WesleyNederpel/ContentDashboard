import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Store } from '../../src/db/store.ts';
import { createTestSession, demoFollowers } from '../../src/domain/testdata.ts';

const NOW = new Date('2026-11-19T20:00:00Z');

test('createTestSession makes a closed is_test session that getOpenSession and listSessions never return', () => {
  const store = Store.open(':memory:');
  try {
    const id = createTestSession(store, NOW);
    const s = store.getSession(id)!;
    assert.equal(s.isTest, true);
    assert.equal(s.origin, 'test');
    assert.deepEqual(s.endedAt, NOW);
    assert.equal(store.getOpenSession(), null);
    assert.deepEqual(store.listSessions(50), []);
    assert.equal(store.getLatestTestSession()?.id, id);
  } finally {
    store.close();
  }
});

test('the test data covers a long name, an emoji name, anonymous rows, a gifted sub and a Bits tie', () => {
  const store = Store.open(':memory:');
  try {
    const id = createTestSession(store, NOW);
    const names = store.chatCounts(id).map((c) => c.name);
    assert.ok(names.some((n) => n.length === 40), 'long name');
    assert.ok(names.some((n) => /\p{Extended_Pictographic}/u.test(n)), 'emoji name');
    const events = store.events(id);
    assert.ok(events.some((e) => e.user === null), 'anonymous row');
    assert.ok(events.some((e) => e.type === 'sub' && e.gifted), 'gifted sub');
    const bits = new Map<string, number>();
    for (const e of events) if (e.type === 'cheer' && e.user) bits.set(e.user.id, (bits.get(e.user.id) ?? 0) + e.amount);
    const totals = [...bits.values()];
    assert.ok(totals.some((t, i) => totals.indexOf(t) !== i), 'two Bits donors on an equal total');
  } finally {
    store.close();
  }
});

test('createTestSession is atomic: when filling throws midway no test session remains', () => {
  const store = Store.open(':memory:');
  try {
    store.insertEvent = () => {
      throw new Error('boom');
    };
    assert.throws(() => createTestSession(store, NOW), /boom/);
    assert.equal(store.getLatestTestSession(), null);
    assert.equal(store.chatCounts(1).length, 0);
  } finally {
    store.close();
  }
});

test('demoFollowers gives a handful of followers inside the last 180 minutes, with a 40-char name and an emoji name', () => {
  const list = demoFollowers(NOW);
  assert.ok(list.length >= 4 && list.length <= 8);
  const start = NOW.getTime() - 180 * 60_000;
  for (const f of list) assert.ok(f.followedAt.getTime() > start && f.followedAt.getTime() <= NOW.getTime());
  assert.equal(new Set(list.map((f) => f.userId)).size, list.length);
  assert.ok(list.some((f) => f.name.length === 40), 'long name');
  assert.ok(list.some((f) => /\p{Extended_Pictographic}/u.test(f.name)), 'emoji name');
});

test('a new test session holds four DonoLink donors', () => {
  const store = Store.open(':memory:');
  try {
    const id = createTestSession(store, NOW);
    const dons = store.events(id).filter((e) => e.source === 'donolink');
    assert.equal(dons.length, 4);
    assert.ok(dons.some((e) => e.user === null)); // anonymous
    assert.ok(dons.some((e) => e.refundedCents > 0)); // partly refunded
    assert.ok(dons.every((e) => e.type === 'donation' && e.currency === 'EUR'));
  } finally {
    store.close();
  }
});
