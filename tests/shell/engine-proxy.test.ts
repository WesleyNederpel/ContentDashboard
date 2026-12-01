import { test } from 'node:test';
import assert from 'node:assert/strict';
import { BAD_SENDER, isMainFrame, proxyRequest, type HttpOpts, type ProxyRequest } from '../../shell/engine-proxy.ts';

type Sent = { opts: HttpOpts; body?: string };
function fake(answer: { status: number; contentType: string; text: string } | Error) {
  const calls: Sent[] = [];
  return {
    calls,
    send: async (opts: HttpOpts, body?: string) => {
      calls.push({ opts, body });
      if (answer instanceof Error) throw answer;
      return answer;
    },
  };
}
const json = (status: number, v: unknown) => ({ status, contentType: 'application/json; charset=utf-8', text: JSON.stringify(v) });

test('clip POST goes to localhost:8765 with the guard headers', async () => {
  const f = fake(json(200, { ok: true }));
  const r = await proxyRequest({ engine: 'clip', method: 'POST', path: '/api/approve/x', body: { a: 1 } }, f);
  assert.deepEqual(r, { ok: true, status: 200, data: { ok: true } });
  const { opts, body } = f.calls[0]!;
  assert.equal(opts.hostname, 'localhost');
  assert.equal(opts.port, 8765);
  assert.equal(opts.method, 'POST');
  assert.equal(opts.path, '/api/approve/x');
  assert.equal(opts.headers['Host'], 'localhost:8765');
  assert.equal(opts.headers['X-ClipEditor'], '1');
  assert.equal(opts.headers['Content-Type'], 'application/json');
  assert.equal(body, JSON.stringify({ a: 1 }));
});

test('live PUT goes to 127.0.0.1:4790 with Origin and Host', async () => {
  const f = fake(json(200, {}));
  await proxyRequest({ engine: 'live', method: 'PUT', path: '/api/settings', body: { x: 1 } }, f);
  const { opts } = f.calls[0]!;
  assert.equal(opts.hostname, '127.0.0.1');
  assert.equal(opts.port, 4790);
  assert.equal(opts.headers['Origin'], 'http://127.0.0.1:4790');
  assert.equal(opts.headers['Host'], '127.0.0.1:4790');
});

test('paths outside /api/ are refused and never sent', async () => {
  for (const engine of ['clip', 'live'] as const) {
    for (const path of ['/tiktok/callback', 'http://x/api/a', '/api/../x', '//x', '/api/a\r\nX: y', '/api/a b', '/api/%2e%2e/x', '', '/apix']) {
      const f = fake(json(200, {}));
      const r = await proxyRequest({ engine, method: 'GET', path }, f);
      assert.equal(r.ok, false, path);
      assert.equal(r.status, 400, path);
      assert.equal(f.calls.length, 0, path);
    }
  }
});

test('answers: json parsed, text wrapped, 4xx carries data.error', async () => {
  assert.deepEqual((await proxyRequest({ engine: 'clip', method: 'GET', path: '/api/a' }, fake(json(200, [1, 2])))), { ok: true, status: 200, data: [1, 2] });
  const t = await proxyRequest({ engine: 'clip', method: 'GET', path: '/api/a' }, fake({ status: 200, contentType: 'text/plain', text: 'hello' }));
  assert.deepEqual(t.data, { error: 'hello' });
  const e = await proxyRequest({ engine: 'live', method: 'POST', path: '/api/a' }, fake(json(403, { error: 'wrong Host' })));
  assert.deepEqual(e, { ok: false, status: 403, data: { error: 'wrong Host' }, error: 'wrong Host' });
});

test('an engine that is down is unreachable', async () => {
  const r = await proxyRequest({ engine: 'clip', method: 'GET', path: '/api/a' }, fake(new Error('connect ECONNREFUSED')));
  assert.deepEqual(r, { ok: false, status: 0, data: null, error: 'unreachable' });
});

test('a GET carries no body', async () => {
  const f = fake(json(200, {}));
  await proxyRequest({ engine: 'clip', method: 'GET', path: '/api/a', body: { no: 1 } } as ProxyRequest, f);
  assert.equal(f.calls[0]!.body, undefined);
});

test('isMainFrame: only the very same main frame passes; a sub-frame, null or undefined does not', () => {
  const main = {};
  assert.equal(isMainFrame(main, main), true);
  assert.equal(isMainFrame({}, main), false);
  assert.equal(isMainFrame(null, main), false);
  assert.equal(isMainFrame(undefined, undefined), false);
  assert.deepEqual(BAD_SENDER, { ok: false, status: 400, data: null, error: 'bad sender' });
});
