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
  style: { accent: '#fff', speedPxPerSec: 10, widthPct: 20, side: 'right', backdropOpacity: 0.5, sectionGapPx: 100 },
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
    side: DEFAULT_SETTINGS.side,
    backdropOpacity: DEFAULT_SETTINGS.backdropOpacity,
    sectionGapPx: DEFAULT_SETTINGS.sectionGapPx,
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

test('loadCredits runs fetch and obs status in parallel and stays within the budget', async () => {
  const { loadCredits } = await import('../../web/overlay/safety.ts');
  const slowFetch = (() => new Promise(() => {})) as unknown as typeof fetch;
  const slowObs = () => new Promise<null>((r) => setTimeout(() => r(null), 200));
  const t0 = Date.now();
  const p = await loadCredits(slowFetch, slowObs, 200, () => NOW);
  assert.ok(Date.now() - t0 < 350, 'took longer than max(fetch, obs)');
  assert.deepEqual(p.sections.map((s) => s.key), ['opening', 'closing']);
});

test('loadCredits falls back on a payload without sections and on unsafe test sessions', async () => {
  const { loadCredits } = await import('../../web/overlay/safety.ts');
  const json = (body: unknown) => (async () => ({ ok: true, json: async () => body })) as unknown as typeof fetch;
  const obs = async () => ({ streaming: true });
  assert.equal((await loadCredits(json({}), obs, 100, () => NOW)).sections.length, 2);
  assert.equal((await loadCredits(json({ ...real, isTest: true }), obs, 100, () => NOW)).isTest, false);
  assert.equal((await loadCredits(json(real), obs, 100, () => NOW)).sessionId, real.sessionId);
});

test('safeSpeed rejects NaN, Infinity and non-positive values', async () => {
  const { safeSpeed } = await import('../../web/overlay/safety.ts');
  assert.equal(safeSpeed(80, 55), 80);
  for (const v of [Number.NaN, Infinity, 0, -5, '9', undefined]) assert.equal(safeSpeed(v, 55), 55);
});

test('decidePlay: not active → notActive; streaming or unknown status → streaming; active and not streaming → ok', async () => {
  const { decidePlay } = await import('../../web/overlay/safety.ts');
  assert.deepEqual(decidePlay(false, { streaming: false }), { ok: false, reason: 'notActive' });
  assert.deepEqual(decidePlay(false, null), { ok: false, reason: 'notActive' });
  assert.deepEqual(decidePlay(true, { streaming: true }), { ok: false, reason: 'streaming' });
  assert.deepEqual(decidePlay(true, null), { ok: false, reason: 'streaming' });
  assert.deepEqual(decidePlay(true, { streaming: false }), { ok: true });
});

test('decidePlay refuses with busy while a real run is active, after notActive and before streaming', async () => {
  const { decidePlay } = await import('../../web/overlay/safety.ts');
  assert.deepEqual(decidePlay(true, { streaming: false }, true), { ok: false, reason: 'busy' });
  assert.deepEqual(decidePlay(true, { streaming: true }, true), { ok: false, reason: 'busy' });
  assert.deepEqual(decidePlay(false, { streaming: false }, true), { ok: false, reason: 'notActive' });
  assert.deepEqual(decidePlay(true, { streaming: false }, false), { ok: true });
});

test('hasSections accepts only objects with a sections array', async () => {
  const { hasSections } = await import('../../web/overlay/safety.ts');
  assert.equal(hasSections(real), true);
  assert.equal(hasSections({ sections: 'x' }), false);
  assert.equal(hasSections({}), false);
  assert.equal(hasSections(null), false);
  assert.equal(hasSections('x'), false);
});

test('previewAllowed is false inside OBS even with preview=1', async () => {
  const { previewAllowed } = await import('../../web/overlay/safety.ts');
  assert.equal(previewAllowed('?preview=1', false), true);
  assert.equal(previewAllowed('?preview=1', true), false);
  assert.equal(previewAllowed('', false), false);
  assert.equal(previewAllowed('?preview=0', false), false);
  assert.equal(previewAllowed('?start=load&preview=1', false), true);
});

test('loadCredits uses the given path', async () => {
  const { loadCredits } = await import('../../web/overlay/safety.ts');
  const urls: string[] = [];
  const f = (async (url: string) => {
    urls.push(url);
    return { ok: true, json: async () => ({ ...real, isTest: true }) };
  }) as unknown as typeof fetch;
  const p = await loadCredits(f, async () => ({ streaming: false }), 100, () => NOW, '/api/credits?test=1');
  assert.deepEqual(urls, ['/api/credits?test=1']);
  assert.equal(p.isTest, true);
  await loadCredits(f, async () => ({ streaming: false }), 100, () => NOW);
  assert.equal(urls[1], '/api/credits');
});

test('a 409 answer falls back to the default credits', async () => {
  const { loadCredits } = await import('../../web/overlay/safety.ts');
  const f = (async () => ({ ok: false, status: 409, json: async () => ({}) })) as unknown as typeof fetch;
  const p = await loadCredits(f, async () => ({ streaming: false }), 100, () => NOW, '/api/credits?test=1');
  assert.equal(p.isTest, false);
  assert.equal(p.sections.length, 2);
});
