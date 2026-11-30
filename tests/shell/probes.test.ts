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
// Fixtures copy the real shape: GET /api/activity = [dashboard.activity_row(...)] (+ the inbox row), GET /api/jobs =
// JobQueue.recent() ({id, kind, state: queued|running|done|failed, ...}). engines/clip/tests/test_engine_identity.py
// (ActivityShape) pins the activity keys.
const stream = (step: string, extra: Record<string, unknown> = {}) => ({
  kind: 'stream', id: '2001', title: 't', date: '2026-11-29', kept: 3, step, waiting_claude: false, error: null, retry: null, failed: [], ...extra,
});
const inbox = (step: string, extra: Record<string, unknown> = {}) => ({
  kind: 'inbox', id: 'inbox', title: 'Inbox', step, waiting_claude: false, error: null, retry: null, failed: [], ...extra,
});
const job = (state: string) => ({ id: 1, kind: 'preview', state, code: null });
const clipFetch = (activity: unknown, jobs: unknown = []) => async (url: string) => {
  if (url.endsWith('/api/activity')) return new Response(JSON.stringify(activity));
  if (url.endsWith('/api/jobs')) return new Response(JSON.stringify(jobs));
  return new Response('nope', { status: 404 });
};

test('clip: nothing running is idle', async () => {
  assert.deepEqual(await clipProbe(clipFetch([]))(), { busy: false });
  assert.deepEqual(await clipProbe(clipFetch([stream('done'), stream('moments'), stream('edit'), inbox('edit')], [job('done'), job('failed')]))(), { busy: false });
});

test('clip: an intake or fetch worker (detached, not in /api/jobs) is busy with reason clip job', async () => {
  for (const step of ['intake', 'fetch']) {
    assert.deepEqual(await clipProbe(clipFetch([stream(step)]))(), { busy: true, reason: 'clip job' }, step);
  }
});

test('clip: a failed intake/fetch row (error set) is not running', async () => {
  assert.deepEqual(await clipProbe(clipFetch([stream('fetch', { error: 'Fetch failed: x.', retry: 'fetch' }), stream('intake', { error: 'Intake failed: y.' })]))(), { busy: false });
});

test('clip: a queued or running job is busy', async () => {
  assert.deepEqual(await clipProbe(clipFetch([], [job('done'), job('running')]))(), { busy: true, reason: 'clip job' });
  assert.deepEqual(await clipProbe(clipFetch([], [job('queued')]))(), { busy: true, reason: 'clip job' });
});

test('clip: an engine that is down, answers garbage or non-200 is idle', async () => {
  assert.deepEqual(await clipProbe(async () => { throw new Error('ECONNREFUSED'); })(), { busy: false });
  assert.deepEqual(await clipProbe(async () => new Response('<html>', { status: 200 }))(), { busy: false });
  assert.deepEqual(await clipProbe(async () => new Response('{}', { status: 500 }))(), { busy: false });
  assert.deepEqual(await clipProbe(clipFetch({ not: 'a list' }, 'nope'))(), { busy: false });
});

test('clip: one endpoint failing does not hide a busy answer from the other', async () => {
  const onlyJobs = async (url: string) => {
    if (url.endsWith('/api/jobs')) return new Response(JSON.stringify([job('running')]));
    throw new Error('down');
  };
  assert.deepEqual(await clipProbe(onlyJobs)(), { busy: true, reason: 'clip job' });
});

test('clip: a failed request is retried once', async () => {
  let calls = 0;
  const flaky = async (url: string) => {
    calls += 1;
    if (calls === 1) throw new Error('boom');
    return new Response(JSON.stringify(url.endsWith('/api/activity') ? [stream('fetch')] : []));
  };
  assert.deepEqual(await clipProbe(flaky)(), { busy: true, reason: 'clip job' });
});

test('clip: a hanging request is aborted after the timeout and is idle', async () => {
  const hang = (_url: string, init?: { signal?: AbortSignal }) =>
    new Promise<Response>((_res, rej) => init?.signal?.addEventListener('abort', () => rej(new Error('aborted'))));
  assert.deepEqual(await clipProbe(hang, 30)(), { busy: false });
});
