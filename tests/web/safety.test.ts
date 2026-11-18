import { test, mock } from 'node:test';
import assert from 'node:assert/strict';
import { mayShow, fallbackPayload, fetchCredits } from '../../web/overlay/safety.ts';
import { DEFAULT_SETTINGS } from '../../src/domain/settings.ts';
import type { CreditsPayload } from '../../src/domain/snapshot.ts';

const NOW = new Date('2026-11-18T20:00:00.000Z');
const real: CreditsPayload = {
  sessionId: 7,
  generatedAt: NOW.toISOString(),
  isTest: false,
  sections: [{ key: 'opening', title: 'A', subtitle: 'B' }],
  style: { accent: '#fff', speedPxPerSec: 10, widthPct: 20 },
};

test('mayShow guards test sessions', () => {
  assert.equal(mayShow(real, null), true);
  assert.equal(mayShow(real, { streaming: true }), true);
  const test_ = { ...real, isTest: true };
  assert.equal(mayShow(test_, { streaming: false }), true);
  assert.equal(mayShow(test_, { streaming: true }), false);
  assert.equal(mayShow(test_, null), false);
});

test('fallbackPayload has only opening and closing with default texts', () => {
  const p = fallbackPayload(NOW);
  assert.equal(p.sessionId, null);
  assert.equal(p.isTest, false);
  assert.equal(p.generatedAt, NOW.toISOString());
  assert.deepEqual(p.sections, [
    { key: 'opening', title: DEFAULT_SETTINGS.openingTitle, subtitle: DEFAULT_SETTINGS.openingSubtitle },
    { key: 'closing', title: DEFAULT_SETTINGS.closingTitle, subtitle: DEFAULT_SETTINGS.closingSubtitle },
  ]);
  assert.deepEqual(p.style, {
    accent: DEFAULT_SETTINGS.accent,
    speedPxPerSec: DEFAULT_SETTINGS.speedPxPerSec,
    widthPct: DEFAULT_SETTINGS.widthPct,
  });
});

test('fetchCredits returns the payload on success', async () => {
  const fetchFn = (async (url: string) => {
    assert.equal(url, '/api/credits');
    return new Response(JSON.stringify(real), { status: 200 });
  }) as unknown as typeof fetch;
  assert.deepEqual(await fetchCredits(fetchFn, 3000, () => NOW), real);
});

test('fetchCredits falls back after timeout or error', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let aborted = false;
  const hanging = ((_u: string, init?: RequestInit) => {
    init?.signal?.addEventListener('abort', () => (aborted = true));
    return new Promise<Response>(() => {});
  }) as unknown as typeof fetch;
  const pending = fetchCredits(hanging, 3000, () => NOW);
  t.mock.timers.tick(3000);
  assert.deepEqual(await pending, fallbackPayload(NOW));
  assert.equal(aborted, true);

  const rejecting = (async () => { throw new Error('down'); }) as unknown as typeof fetch;
  assert.deepEqual(await fetchCredits(rejecting, 3000, () => NOW), fallbackPayload(NOW));

  const err500 = (async () => new Response('x', { status: 500 })) as unknown as typeof fetch;
  assert.deepEqual(await fetchCredits(err500, 3000, () => NOW), fallbackPayload(NOW));

  const badJson = (async () => new Response('not json', { status: 200 })) as unknown as typeof fetch;
  assert.deepEqual(await fetchCredits(badJson, 3000, () => NOW), fallbackPayload(NOW));
});
