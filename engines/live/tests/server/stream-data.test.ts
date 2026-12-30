import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Store } from '../../src/db/store.ts';
import type { StreamDataFrame } from '../../src/domain/stream-data.ts';
import { StreamDataHub } from '../../src/server/stream-data.ts';
import { applyGoals } from '../../src/domain/goals.ts';

const log = { info() {}, warn() {}, error() {} };
const settle = () => new Promise((r) => setTimeout(r, 5));

function setup(total: number | null = 10, follower: string | null = 'emma') {
  const store = Store.open(':memory:');
  const calls = { n: 0 };
  const state = { total, follower };
  const make = () =>
    new StreamDataHub({
      store,
      log,
      latestFollower: async () => (calls.n++, state.follower),
      subTotal: async () => state.total,
      dbMs: 60_000,
      twitchMs: 60_000,
    });
  return { store, calls, state, make };
}

test('polls Twitch only once an overlay is open and sends only changes', async (t) => {
  const { store, calls, make } = setup();
  const hub = make();
  t.after(() => hub.stop());
  await settle();
  assert.equal(calls.n, 0);
  const frames: StreamDataFrame[] = [];
  const off = hub.subscribe((f) => frames.push(f));
  assert.equal(frames.length, 1); // right away
  await settle();
  assert.equal(frames.length, 2);
  assert.equal(frames[1]!.latest.follower?.name, 'emma');
  hub.push();
  assert.equal(frames.length, 2);
  applyGoals(store, { donation: { enabled: false, title: '', target: 0 }, subs: { enabled: true, title: 'HK', target: 75 } }, 10);
  hub.push();
  assert.deepEqual(frames[2]!.goals.subs, { title: 'HK', target: 75, current: 10 });
  off();
  hub.push();
  assert.equal(frames.length, 3);
});

test('a Twitch failure keeps the last numbers, also after a restart', async (t) => {
  const { state, make } = setup();
  const hub = make();
  t.after(() => hub.stop());
  await hub.pollTwitch();
  state.total = null;
  state.follower = null;
  await hub.pollTwitch();
  assert.equal(hub.subTotal, 10);
  assert.equal(make().subTotal, 10);
});

test('a poll that ends after stop() leaves the closed store alone', async () => {
  const { store, make } = setup();
  const hub = make();
  const poll = hub.pollTwitch();
  hub.stop();
  store.close();
  await poll;
  assert.equal(hub.subTotal, null);
});
