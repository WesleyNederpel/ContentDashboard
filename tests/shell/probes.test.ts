import { test } from 'node:test';
import assert from 'node:assert/strict';
import { liveProbe } from '../../shell/probes.ts';

const json = (body: unknown, status = 200) => async () => new Response(JSON.stringify(body), { status });
const NOW = Date.parse('2026-11-30T20:00:00Z');
const ago = (ms: number) => new Date(NOW - ms).toISOString();
const H = 3_600_000;
const M = 60_000;
const withSession = (origin: string, ageMs: number) =>
  liveProbe(json({ twitch: 'connected', session: { id: 1, origin, startedAt: ago(ageMs), endedAt: null } }), 3000, undefined, () => NOW);

test('an open session is busy with reason live', async () => {
  const probe = liveProbe(json({ twitch: 'connected', session: { id: 3, origin: 'stream_online', startedAt: new Date().toISOString(), endedAt: null } }));
  assert.deepEqual(await probe(), { busy: true, reason: 'live' });
});

test('no session is idle', async () => {
  assert.deepEqual(await liveProbe(json({ twitch: 'connected', session: null }))(), { busy: false });
  assert.deepEqual(await liveProbe(json({ twitch: 'connected' }))(), { busy: false });
});

test('a session that already ended is idle', async () => {
  const probe = liveProbe(json({ session: { id: 3, endedAt: '2026-11-30T20:00:00.000Z' } }));
  assert.deepEqual(await probe(), { busy: false });
});

test('a fetch error is idle (an engine that is down is not live)', async () => {
  const probe = liveProbe(async () => {
    throw new Error('ECONNREFUSED');
  });
  assert.deepEqual(await probe(), { busy: false });
});

test('a non-200 response is idle', async () => {
  assert.deepEqual(await liveProbe(json({ session: { id: 1, origin: 'stream_online', startedAt: new Date().toISOString(), endedAt: null } }, 500))(), { busy: false });
});

test('invalid JSON is idle', async () => {
  assert.deepEqual(await liveProbe(async () => new Response('<html>', { status: 200 }))(), { busy: false });
});

test('a hanging request is aborted after the timeout and is idle', async () => {
  const probe = liveProbe(
    (_url, init) =>
      new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new Error('aborted')));
      }),
    50,
  );
  assert.deepEqual(await probe(), { busy: false });
});

test('an implicit session older than 30 minutes is stale (late donation) and idle', async () => {
  assert.deepEqual(await withSession('implicit', 2 * H)(), { busy: false });
  assert.deepEqual(await withSession('implicit', 5 * M)(), { busy: true, reason: 'live' });
});

test('any session older than 12 hours is stale and idle', async () => {
  assert.deepEqual(await withSession('stream_online', 13 * H)(), { busy: false });
  assert.deepEqual(await withSession('stream_online', 1 * H)(), { busy: true, reason: 'live' });
  assert.deepEqual(await withSession('manual', 11 * H)(), { busy: true, reason: 'live' });
});

test('twitch down but OBS showing the overlay counts as live', async () => {
  const body = (twitch: string, overlayClients: number) => json({ twitch, overlayClients, session: null });
  assert.deepEqual(await liveProbe(body('error', 1))(), { busy: true, reason: 'live' });
  assert.deepEqual(await liveProbe(body('error', 0))(), { busy: false });
  assert.deepEqual(await liveProbe(body('connected', 2))(), { busy: false });
});

test('a failed request is retried once before counting idle', async () => {
  let calls = 0;
  const flaky = async () => {
    calls += 1;
    if (calls === 1) throw new Error('boom');
    return new Response(JSON.stringify({ twitch: 'connected', session: { id: 1, origin: 'stream_online', startedAt: new Date().toISOString(), endedAt: null } }));
  };
  assert.deepEqual(await liveProbe(flaky)(), { busy: true, reason: 'live' });
  calls = 0;
  const dead = async () => {
    calls += 1;
    throw new Error('down');
  };
  assert.deepEqual(await liveProbe(dead)(), { busy: false });
  assert.equal(calls, 2);
});
