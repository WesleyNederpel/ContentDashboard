import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Store } from '../../src/db/store.ts';
import { applyGoals, describeGoals, loadGoals } from '../../src/domain/goals.ts';
import { buildStreamData } from '../../src/domain/stream-data.ts';
import { createTestSession } from '../../src/domain/testdata.ts';
import type { PaidType } from '../../src/domain/types.ts';

const NOW = new Date('2026-12-30T20:00:00.000Z');
const goal = (over = {}) => ({ enabled: true, title: 'Nieuwe PC', target: 250_000, ...over });

function setup() {
  const store = Store.open(':memory:');
  const session = store.openSession('manual', NOW);
  let n = 0;
  const add = (type: PaidType, name: string | null, amount: number, minute = ++n, refundedCents = 0) =>
    store.insertEvent({
      sessionId: session,
      source: type === 'donation' ? 'donolink' : 'twitch',
      externalId: `${type}-${++n}`,
      type,
      user: name ? { id: name, login: name, name } : null,
      amount,
      refundedCents,
      currency: null,
      occurredAt: new Date(NOW.getTime() + minute * 60_000),
      raw: {},
    });
  const view = (subs: number | null = null) => describeGoals(store, loadGoals(store), subs);
  return { store, add, view };
}

test('goals are off until set', () => {
  const { store } = setup();
  assert.deepEqual(buildStreamData(store, null, 12).goals, { donation: null, subs: null });
});

test('a set amount is the starting point; later donations are added, refunds taken off', () => {
  const { store, add, view } = setup();
  add('donation', 'Eerder', 9900);
  assert.deepEqual(applyGoals(store, { donation: goal({ current: 100_000 }), subs: goal({ enabled: false }) }, null), { ok: true });
  assert.equal(view().donation.current, 100_000);
  add('donation', 'Kaas', 500);
  add('donation', 'Terug', 1500, 50, 1500);
  assert.equal(view().donation.current, 100_500);
  // saving without `current` (only the name changed) keeps counting
  applyGoals(store, { donation: goal({ title: 'Stoel' }), subs: goal({ enabled: false }) }, null);
  assert.equal(view().donation.current, 100_500);
  assert.equal(view().donation.title, 'Stoel');
});

test('an old donation that arrives late still counts', () => {
  const { store, add, view } = setup();
  applyGoals(store, { donation: goal({ current: 0 }), subs: goal({ enabled: false }) }, null);
  add('donation', 'Laat', 700, -20);
  assert.equal(view().donation.current, 700);
});

test('the sub goal follows the Twitch total from the count that was set', () => {
  const { store, view } = setup();
  applyGoals(store, { donation: goal({ enabled: false }), subs: goal({ title: 'Hello Kitty', target: 75, current: 60 }) }, 63);
  assert.equal(view(63).subs.current, 60);
  assert.equal(view(66).subs.current, 63);
  assert.equal(view(null).subs.current, null);
});

test('invalid goals are refused and change nothing', () => {
  const { store } = setup();
  const off = { enabled: false, title: '', target: 0 };
  const bad = (donation: unknown, subs: unknown = off, total: number | null = null) => {
    const r = applyGoals(store, { donation, subs }, total);
    assert.equal(r.ok, false);
    return r.ok ? [] : r.errors;
  };
  assert.equal(bad(goal({ title: ' ' })).length, 1);
  assert.equal(bad(goal({ title: 'x'.repeat(25) })).length, 1);
  assert.equal(bad(goal({ target: 0 })).length, 1);
  assert.equal(bad(goal({ target: null })).length, 1); // NaN becomes null in JSON
  assert.equal(bad(goal({ current: null })).length, 1);
  assert.equal(bad(off, goal({ current: 5 })).length, 1); // no Twitch total to count from
  assert.equal(applyGoals(store, null, null).ok, false);
  assert.equal(store.getSetting('goals'), undefined);
});

test('latest items: newest first, no test data, no refunded donation, anonymous has no name', () => {
  const { store, add } = setup();
  add('sub', 'Oud', 1, 1);
  add('resub', 'Chimie', 14, 2);
  add('giftsub', 'Gever', 5, 3);
  add('donation', null, 500, 4);
  add('donation', 'Terug', 1500, 5, 1500);
  add('cheer', 'Bits', 300, 6);
  createTestSession(store, new Date(NOW.getTime() + 999 * 60_000));
  assert.deepEqual(buildStreamData(store, 'emma', null).latest, {
    follower: { name: 'emma', amount: null },
    sub: { name: 'Chimie', amount: null },
    donation: { name: null, amount: 500 },
    bits: { name: 'Bits', amount: 300 },
  });
});

test('donations made while the app was off count for the goal and as the latest one, not for a session', () => {
  const { store, add, view } = setup();
  const off = (externalId: string, name: string | null, cents: number, minute: number) =>
    store.insertOfflineDonation({ externalId, name, cents, refundedCents: 0, occurredAt: new Date(NOW.getTime() + minute * 60_000) });
  off('d1', 'Eerder', 900, 1);
  applyGoals(store, { donation: goal({ current: 1000 }), subs: goal({ enabled: false }) }, null);
  add('donation', 'Live', 200, 5);
  assert.equal(off('d2', 'Nacht', 500, 9), true);
  assert.equal(off('d2', 'Nacht', 500, 9), false);
  assert.equal(view().donation.current, 1700);
  assert.deepEqual(buildStreamData(store, null, null).latest.donation, { name: 'Nacht', amount: 500 });
  assert.equal(store.updateRefund('donolink', 'd2', 500), true);
  assert.equal(view().donation.current, 1200);
  assert.deepEqual(buildStreamData(store, null, null).latest.donation, { name: 'Live', amount: 200 });
});
