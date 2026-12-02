import { test } from 'node:test';
import assert from 'node:assert/strict';
import { applyStreamsRole, retryStreamsOff, streamsOn } from '../../shell/roles.ts';

function deps(running: boolean, busy: boolean) {
  const calls = { start: 0, stop: 0 };
  return {
    calls,
    d: {
      isLiveRunning: () => running,
      liveIdle: async () => (busy ? { busy: true, reason: 'live' } : { busy: false }),
      start: () => { calls.start++; },
      stop: async () => { calls.stop++; },
    },
  };
}

test('streams defaults to on and only an explicit false turns it off', () => {
  assert.equal(streamsOn({}), true);
  assert.equal(streamsOn({ streams: true }), true);
  assert.equal(streamsOn({ streams: false }), false);
});

test('switching off while live is not applied and stops nothing', async () => {
  const { calls, d } = deps(true, true);
  assert.deepEqual(await applyStreamsRole(false, d), { applied: false, reason: 'live' });
  assert.equal(calls.stop, 0);
});

test('switching off while idle stops the live engine once', async () => {
  const { calls, d } = deps(true, false);
  assert.deepEqual(await applyStreamsRole(false, d), { applied: true });
  assert.equal(calls.stop, 1);
});

test('switching on starts the engine only when it is not running', async () => {
  const a = deps(false, false);
  assert.deepEqual(await applyStreamsRole(true, a.d), { applied: true });
  assert.equal(a.calls.start, 1);
  const b = deps(true, false);
  await applyStreamsRole(true, b.d);
  assert.equal(b.calls.start, 0);
});

function retry(savedOff: boolean, applied: boolean) {
  const calls = { apply: 0, stop: 0 };
  return {
    calls,
    d: {
      savedOff: () => savedOff,
      apply: async () => {
        calls.apply++;
        return applied ? { applied: true } : { applied: false };
      },
      stopRetrying: () => { calls.stop++; },
    },
  };
}

test('the switch-off retry stops without acting when the saved flag is back on', async () => {
  const { calls, d } = retry(false, true);
  assert.equal(await retryStreamsOff(d), 'cancelled');
  assert.deepEqual(calls, { apply: 0, stop: 1 });
});

test('the switch-off retry keeps waiting while live, stops once applied', async () => {
  const live = retry(true, false);
  assert.equal(await retryStreamsOff(live.d), 'waiting');
  assert.deepEqual(live.calls, { apply: 1, stop: 0 });
  const idle = retry(true, true);
  assert.equal(await retryStreamsOff(idle.d), 'applied');
  assert.deepEqual(idle.calls, { apply: 1, stop: 1 });
});
