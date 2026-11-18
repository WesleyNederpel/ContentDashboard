import { test } from 'node:test';
import assert from 'node:assert/strict';
import { next, TIMINGS, type PlayerState } from '../../web/overlay/player.ts';

const idle: PlayerState = { phase: 'idle', runId: 0 };

test('player runs a full cycle', () => {
  let s = next(idle, { type: 'activate' });
  assert.deepEqual(s, { phase: 'loading', runId: 1 });
  s = next(s, { type: 'loaded', runId: 1 });
  assert.equal(s.phase, 'fadingIn');
  s = next(s, { type: 'phaseDone', runId: 1 });
  assert.equal(s.phase, 'scrolling');
  s = next(s, { type: 'phaseDone', runId: 1 });
  assert.equal(s.phase, 'fadingOut');
  s = next(s, { type: 'phaseDone', runId: 1 });
  assert.deepEqual(s, { phase: 'idle', runId: 1 });
});

test('deactivate stops from any phase except idle', () => {
  for (const phase of ['loading', 'fadingIn', 'scrolling', 'fadingOut'] as const) {
    const s = next({ phase, runId: 3 }, { type: 'deactivate' });
    assert.deepEqual(s, { phase: 'stopping', runId: 3 });
    assert.deepEqual(next(s, { type: 'phaseDone', runId: 3 }), { phase: 'idle', runId: 3 });
  }
  assert.deepEqual(next(idle, { type: 'deactivate' }), idle);
});

test('activate during stopping or scrolling starts a new run', () => {
  for (const phase of ['stopping', 'scrolling'] as const) {
    assert.deepEqual(next({ phase, runId: 4 }, { type: 'activate' }), { phase: 'loading', runId: 5 });
  }
});

test('activate while loading or fading in never starts a second run', () => {
  for (const phase of ['loading', 'fadingIn'] as const) {
    const s: PlayerState = { phase, runId: 2 };
    assert.deepEqual(next(s, { type: 'activate' }), s);
  }
});

test('events with a stale runId are ignored', () => {
  const loading: PlayerState = { phase: 'loading', runId: 2 };
  assert.deepEqual(next(loading, { type: 'loaded', runId: 1 }), loading);
  const scrolling: PlayerState = { phase: 'scrolling', runId: 2 };
  assert.deepEqual(next(scrolling, { type: 'phaseDone', runId: 1 }), scrolling);
  const stopping: PlayerState = { phase: 'stopping', runId: 2 };
  assert.deepEqual(next(stopping, { type: 'phaseDone', runId: 1 }), stopping);
});

test('TIMINGS values', () => {
  assert.deepEqual({ ...TIMINGS }, { fetchTimeoutMs: 3000, fadeInMs: 1000, fadeOutMs: 2000, stopMs: 500 });
});
