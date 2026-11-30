import { test } from 'node:test';
import assert from 'node:assert/strict';
import { liveProbe, clipProbe } from '../../shell/probes.ts';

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

// ---- clipProbe ----
// GET /api/busy is answered by the --engine dashboard: {"busy": bool, "reasons": [...]} (engines/clip/tests/test_engine_busy.py
// pins it). The probe never reads stream statuses: those say nothing about a live worker.
const busyBody = (busy: boolean, reasons: string[] = []) => ({ busy, reasons });
const running = () => true;
const clipFetch = (body: unknown, seen: string[] = []) => async (url: string) => {
  seen.push(url);
  if (url.endsWith('/api/busy')) return new Response(JSON.stringify(body));
  return new Response('nope', { status: 404 });
};

test('clip: the engine says it is idle', async () => {
  assert.deepEqual(await clipProbe(running, clipFetch(busyBody(false)))(), { busy: false });
});

test('clip: the engine says it is busy: reason clip job, from /api/busy only', async () => {
  const seen: string[] = [];
  assert.deepEqual(await clipProbe(running, clipFetch(busyBody(true, ['stream 1 worker running']), seen))(), { busy: true, reason: 'clip job' });
  assert.deepEqual(seen, ['http://127.0.0.1:8765/api/busy']);
});

test('clip: when the clip engine is not ours and running, nothing is asked and it is idle', async () => {
  let calls = 0;
  const f = async () => {
    calls += 1;
    return new Response(JSON.stringify(busyBody(true)));
  };
  assert.deepEqual(await clipProbe(() => false, f)(), { busy: false });
  assert.equal(calls, 0);
});

test('clip: an engine that is down, answers garbage or non-200 is idle', async () => {
  assert.deepEqual(await clipProbe(running, async () => { throw new Error('ECONNREFUSED'); })(), { busy: false });
  assert.deepEqual(await clipProbe(running, async () => new Response('<html>', { status: 200 }))(), { busy: false });
  assert.deepEqual(await clipProbe(running, async () => new Response('{}', { status: 500 }))(), { busy: false });
  assert.deepEqual(await clipProbe(running, clipFetch({ not: 'busy' }))(), { busy: false });
  assert.deepEqual(await clipProbe(running, clipFetch({ busy: 'yes' }))(), { busy: false });
});

test('clip: a failed request is retried once', async () => {
  let calls = 0;
  const flaky = async () => {
    calls += 1;
    if (calls === 1) throw new Error('boom');
    return new Response(JSON.stringify(busyBody(true)));
  };
  assert.deepEqual(await clipProbe(running, flaky)(), { busy: true, reason: 'clip job' });
});

test('clip: a hanging request is aborted after the timeout and is idle', async () => {
  const hang = (_url: string, init?: { signal?: AbortSignal }) =>
    new Promise<Response>((_res, rej) => init?.signal?.addEventListener('abort', () => rej(new Error('aborted'))));
  assert.deepEqual(await clipProbe(running, hang, 30)(), { busy: false });
});
