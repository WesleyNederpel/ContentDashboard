import { test } from 'node:test';
import assert from 'node:assert/strict';
import { liveProbe } from '../../shell/probes.ts';

const json = (body: unknown, status = 200) => async () => new Response(JSON.stringify(body), { status });

test('an open session is busy with reason live', async () => {
  const probe = liveProbe(json({ twitch: 'connected', session: { id: 3, endedAt: null } }));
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
  assert.deepEqual(await liveProbe(json({ session: { id: 1, endedAt: null } }, 500))(), { busy: false });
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
