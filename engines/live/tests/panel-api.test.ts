import { afterEach, test } from 'node:test';
import assert from 'node:assert/strict';
import { apiUrl, ApiError, getJson, sendJson, setTransport, UNREACHABLE } from '../web/panel/api.ts';

const json = (body: unknown, status = 200): Response => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

afterEach(() => {
  // Back to the default transport so other tests (and /paneel's behaviour) are unaffected.
  setTransport({ fetch: (input, init) => globalThis.fetch(input, init), base: '' });
});

test('setTransport: getJson and sendJson use the given fetch and prefix the base', async () => {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const fake = (async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    return json({ ok: true });
  }) as unknown as typeof fetch;
  setTransport({ fetch: fake, base: 'http://127.0.0.1:4790' });
  assert.deepEqual(await getJson('/api/status'), { ok: true });
  assert.equal(calls[0]!.url, 'http://127.0.0.1:4790/api/status');
  const res = await sendJson('POST', '/api/preview', { a: 1 });
  assert.equal(res.status, 200);
  assert.equal(calls[1]!.url, 'http://127.0.0.1:4790/api/preview');
  assert.equal(calls[1]!.init?.method, 'POST');
});

test('without setTransport the path stays relative and the global fetch is used', async () => {
  const seen: string[] = [];
  const original = globalThis.fetch;
  globalThis.fetch = (async (url: string) => {
    seen.push(String(url));
    return json({ n: 1 });
  }) as unknown as typeof fetch;
  try {
    assert.deepEqual(await getJson('/api/status'), { n: 1 });
    assert.deepEqual(seen, ['/api/status']);
  } finally {
    globalThis.fetch = original;
  }
});

test("the proxy's 'unreachable' answer becomes the readable unreachable text", async () => {
  const down = (async () => json({ error: 'unreachable' }, 503)) as unknown as typeof fetch;
  await assert.rejects(getJson('/api/status', down), (e: unknown) => e instanceof ApiError && e.message === UNREACHABLE);
  const res = await sendJson<{ error: string }>('POST', '/api/preview', {}, down);
  assert.deepEqual(res, { status: 503, data: { error: UNREACHABLE } });
});

test('apiUrl follows the transport base', () => {
  assert.equal(apiUrl('/overlay?preview=1'), '/overlay?preview=1');
  setTransport({ fetch: globalThis.fetch, base: 'http://127.0.0.1:4790' });
  assert.equal(apiUrl('/overlay?preview=1'), 'http://127.0.0.1:4790/overlay?preview=1');
});
