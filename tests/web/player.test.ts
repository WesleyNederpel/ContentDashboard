import { test } from 'node:test';
import assert from 'node:assert/strict';
import { next, realRunActive, TIMINGS, type PlayerState } from '../../web/overlay/player.ts';

const idle: PlayerState = { phase: 'idle', runId: 0, test: false };

test('player runs a full cycle', () => {
  let s = next(idle, { type: 'activate' });
  assert.deepEqual(s, { phase: 'loading', runId: 1, test: false });
  s = next(s, { type: 'loaded', runId: 1 });
  assert.equal(s.phase, 'fadingIn');
  s = next(s, { type: 'phaseDone', runId: 1 });
  assert.equal(s.phase, 'scrolling');
  s = next(s, { type: 'phaseDone', runId: 1 });
  assert.equal(s.phase, 'fadingOut');
  s = next(s, { type: 'phaseDone', runId: 1 });
  assert.deepEqual(s, { phase: 'idle', runId: 1, test: false });
});

test('deactivate stops from any phase except idle', () => {
  for (const phase of ['loading', 'fadingIn', 'scrolling', 'fadingOut'] as const) {
    const s = next({ phase, runId: 3, test: false }, { type: 'deactivate' });
    assert.deepEqual(s, { phase: 'stopping', runId: 3, test: false });
    assert.deepEqual(next(s, { type: 'phaseDone', runId: 3 }), { phase: 'idle', runId: 3, test: false });
  }
  assert.deepEqual(next(idle, { type: 'deactivate' }), idle);
});

test('activate during stopping or scrolling starts a new run', () => {
  for (const phase of ['stopping', 'scrolling'] as const) {
    assert.deepEqual(next({ phase, runId: 4, test: false }, { type: 'activate' }), { phase: 'loading', runId: 5, test: false });
  }
});

test('activate while loading or fading in never starts a second run', () => {
  for (const phase of ['loading', 'fadingIn'] as const) {
    const s: PlayerState = { phase, runId: 2, test: false };
    assert.deepEqual(next(s, { type: 'activate' }), s);
  }
});

test('events with a stale runId are ignored', () => {
  const loading: PlayerState = { phase: 'loading', runId: 2, test: false };
  assert.deepEqual(next(loading, { type: 'loaded', runId: 1 }), loading);
  const scrolling: PlayerState = { phase: 'scrolling', runId: 2, test: false };
  assert.deepEqual(next(scrolling, { type: 'phaseDone', runId: 1 }), scrolling);
  const stopping: PlayerState = { phase: 'stopping', runId: 2, test: false };
  assert.deepEqual(next(stopping, { type: 'phaseDone', runId: 1 }), stopping);
});

test('TIMINGS values', () => {
  assert.deepEqual({ ...TIMINGS }, { fetchTimeoutMs: 3000, fadeInMs: 1000, fadeOutMs: 2000, stopMs: 500 });
});

test('activate with test true starts a test run; a real activate during it starts a new real run', () => {
  const t = next(idle, { type: 'activate', test: true });
  assert.deepEqual(t, { phase: 'loading', runId: 1, test: true });
  const real = next(t, { type: 'activate' });
  assert.deepEqual(real, { phase: 'loading', runId: 2, test: false });
  const scrolling: PlayerState = { phase: 'scrolling', runId: 5, test: true };
  assert.deepEqual(next(scrolling, { type: 'activate' }), { phase: 'loading', runId: 6, test: false });
  assert.equal(next(scrolling, { type: 'deactivate' }).test, true);
});

test('a test activate never replaces a real run that is still starting', () => {
  const s: PlayerState = { phase: 'loading', runId: 2, test: false };
  assert.equal(next(s, { type: 'activate', test: true }), s);
});

test('a test activate is refused in every non-idle phase of a real run, and allowed over a test run', () => {
  for (const phase of ['loading', 'fadingIn', 'scrolling', 'fadingOut', 'stopping'] as const) {
    const s: PlayerState = { phase, runId: 3, test: false };
    assert.equal(next(s, { type: 'activate', test: true }), s);
  }
  assert.deepEqual(next({ phase: 'scrolling', runId: 3, test: true }, { type: 'activate', test: true }), { phase: 'loading', runId: 4, test: true });
  assert.deepEqual(next({ phase: 'idle', runId: 3, test: false }, { type: 'activate', test: true }), { phase: 'loading', runId: 4, test: true });
});

test('realRunActive is true only for a non-idle real run', () => {
  assert.equal(realRunActive({ phase: 'scrolling', runId: 1, test: false }), true);
  assert.equal(realRunActive({ phase: 'idle', runId: 1, test: false }), false);
  assert.equal(realRunActive({ phase: 'scrolling', runId: 1, test: true }), false);
});
