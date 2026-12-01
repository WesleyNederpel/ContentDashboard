import { test } from 'node:test';
import assert from 'node:assert/strict';
import { clipMediaUrl, createEngineClients, EngineError } from '../../ui/api.ts';

test('clipMediaUrl encodes every part', () => {
  assert.equal(clipMediaUrl('previews', 'a b#.mp4'), 'http://localhost:8765/previews/a%20b%23.mp4');
  assert.equal(clipMediaUrl('media', 'output', 'x/y z.mp4'), 'http://localhost:8765/media/output/x/y%20z.mp4');
});

test('clipMediaUrl serves the audio of a stream from /streams/<vod>/audio', () => {
  assert.equal(clipMediaUrl('audio', '123'), 'http://localhost:8765/streams/123/audio');
  assert.equal(clipMediaUrl('audio', 'a b'), 'http://localhost:8765/streams/a%20b/audio');
});

test('liveFetch turns a failed answer into a Response', async () => {
  const { liveFetch } = createEngineClients(async () => ({ ok: false, status: 422, data: { errors: ['bad'] } }));
  const res = await liveFetch('/api/settings', { method: 'PUT', body: '{"a":1}' });
  assert.equal(res.status, 422);
  assert.deepEqual(await res.json(), { errors: ['bad'] });
});

test('liveFetch sends method, path and parsed body', async () => {
  let seen: unknown;
  const { liveFetch } = createEngineClients(async (r) => ((seen = r), { ok: true, status: 200, data: { z: 1 } }));
  const res = await liveFetch('http://127.0.0.1:4790/api/x?y=1', { method: 'POST', body: '{"a":1}' });
  assert.deepEqual(seen, { engine: 'live', method: 'POST', path: '/api/x?y=1', body: { a: 1 } });
  assert.equal(res.status, 200);
});

test('clip.get returns data and throws EngineError on failure', async () => {
  const ok = createEngineClients(async () => ({ ok: true, status: 200, data: { n: 1 } }));
  assert.deepEqual(await ok.clip.get('/api/a'), { n: 1 });
  const bad = createEngineClients(async () => ({ ok: false, status: 0, data: null, error: 'unreachable' }));
  await assert.rejects(bad.clip.post('/api/a', {}), (e: unknown) => e instanceof EngineError && e.status === 0 && e.message === 'unreachable');
});

test('liveFetch builds a Response for null-body statuses without throwing', async () => {
  for (const status of [204, 205, 304]) {
    const { liveFetch } = createEngineClients(async () => ({ ok: true, status, data: { ignored: true } }));
    const res = await liveFetch('/api/x', { method: 'DELETE' });
    assert.equal(res.status, status);
    assert.equal(await res.text(), '');
  }
});

test('liveFetch keeps the error text of an unreachable engine in the body', async () => {
  const { liveFetch } = createEngineClients(async () => ({ ok: false, status: 0, data: null, error: 'unreachable' }));
  const res = await liveFetch('/api/status');
  assert.equal(res.status, 503);
  assert.deepEqual(await res.json(), { error: 'unreachable' });
});
