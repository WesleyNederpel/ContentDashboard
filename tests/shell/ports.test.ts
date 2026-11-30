import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:net';
import { createServer as createHttpServer } from 'node:http';
import { portOwner, engineOwner } from '../../shell/ports.ts';

const CODE = 'C:\\Users\\w\\app\\resources\\engines\\clip';
const URL = 'http://127.0.0.1:4790/api/status';

test('nothing listening: free, and the status url is never fetched', async () => {
  let fetched = 0;
  const r = await portOwner(4790, URL, {
    connect: async () => false,
    fetchOk: async () => {
      fetched++;
      return true;
    },
  });
  assert.equal(r, 'free');
  assert.equal(fetched, 0);
});

test('listening and our status url answers: ours', async () => {
  const urls: string[] = [];
  const r = await portOwner(4790, URL, {
    connect: async () => true,
    fetchOk: async (u) => {
      urls.push(u);
      return true;
    },
  });
  assert.equal(r, 'ours');
  assert.deepEqual(urls, [URL]);
});

test('listening but the status url does not answer: other', async () => {
  const r = await portOwner(4790, URL, { connect: async () => true, fetchOk: async () => false });
  assert.equal(r, 'other');
});

test('real defaults: a closed port is free, an open plain port is other', async () => {
  const srv = createServer((s) => s.destroy());
  await new Promise<void>((res) => srv.listen(0, '127.0.0.1', res));
  const port = (srv.address() as { port: number }).port;
  try {
    assert.equal(await portOwner(port, `http://127.0.0.1:${port}/x`), 'other');
  } finally {
    await new Promise((res) => srv.close(res));
  }
  assert.equal(await portOwner(port, `http://127.0.0.1:${port}/x`), 'free');
});

const ENGINE_URL = 'http://127.0.0.1:8765/api/engine';

test('engine identity: only an answer with engine:true is ours', async () => {
  const deps = (body: unknown) => ({ connect: async () => true, fetchOk: async () => false, fetchJson: async () => body });
  assert.equal(await engineOwner(8765, ENGINE_URL, CODE, deps({ engine: true, code: CODE })), 'ours');
  assert.equal(await engineOwner(8765, ENGINE_URL, CODE, deps({ engine: false })), 'other');
  assert.equal(await engineOwner(8765, ENGINE_URL, CODE, deps(null)), 'other', 'an old dashboard answers 404: not ours');
  assert.equal(await engineOwner(8765, ENGINE_URL, CODE, deps('engine')), 'other');
});

test('engine identity: engine:true from another code dir (old install, dev copy) is not ours; path compare ignores case, slashes, a trailing slash', async () => {
  const deps = (body: unknown) => ({ connect: async () => true, fetchOk: async () => false, fetchJson: async () => body });
  assert.equal(await engineOwner(8765, ENGINE_URL, CODE, deps({ engine: true, code: 'C:\\other\\engines\\clip' })), 'other');
  assert.equal(await engineOwner(8765, ENGINE_URL, CODE, deps({ engine: true })), 'other', 'no code given');
  assert.equal(await engineOwner(8765, ENGINE_URL, CODE, deps({ engine: true, code: CODE.toUpperCase().replaceAll('\\', '/') })), 'ours');
  assert.equal(await engineOwner(8765, ENGINE_URL, CODE, deps({ engine: true, code: CODE + '\\' })), 'ours');
});

test('engine identity: a free port is free and nothing is fetched', async () => {
  let fetched = 0;
  const r = await engineOwner(8765, ENGINE_URL, CODE, {
    connect: async () => false,
    fetchOk: async () => true,
    fetchJson: async () => {
      fetched++;
      return { engine: true };
    },
  });
  assert.equal(r, 'free');
  assert.equal(fetched, 0);
});

test('engine identity with the real fetch: a plain http server answering 404 is other, one answering engine:true is ours', async () => {
  for (const [status, body, want] of [
    [404, '{"error":"not found"}', 'other'],
    [200, JSON.stringify({ engine: true, code: CODE }), 'ours'],
    [200, '<html>', 'other'],
  ] as const) {
    const srv = createHttpServer((_req, res) => {
      res.writeHead(status, { 'Content-Type': 'application/json' }).end(body);
    });
    await new Promise<void>((res) => srv.listen(0, '127.0.0.1', res));
    const port = (srv.address() as { port: number }).port;
    try {
      assert.equal(await engineOwner(port, `http://127.0.0.1:${port}/api/engine`, CODE), want);
    } finally {
      await new Promise((res) => srv.close(res));
    }
  }
});

const deps = (body: unknown) => ({ connect: async () => true, fetchOk: async () => false, fetchJson: async () => body });
test('engineOwner compares real paths: a junction to the code dir is the same dir; a missing path falls back to a plain compare', async () => {
  const { mkdtempSync, mkdirSync, symlinkSync, rmSync } = await import('node:fs');
  const { tmpdir } = await import('node:os');
  const { join } = await import('node:path');
  const dir = mkdtempSync(join(tmpdir(), 'own-'));
  try {
    const real = join(dir, 'real', 'engines', 'clip');
    mkdirSync(real, { recursive: true });
    const link = join(dir, 'link');
    symlinkSync(join(dir, 'real'), link, 'junction');
    const viaLink = join(link, 'engines', 'clip');
    assert.equal(await engineOwner(8765, ENGINE_URL, viaLink, deps({ engine: true, code: real })), 'ours');
    assert.equal(await engineOwner(8765, ENGINE_URL, real, deps({ engine: true, code: viaLink })), 'ours');
    const gone = join(dir, 'nope', 'clip');
    assert.equal(await engineOwner(8765, ENGINE_URL, gone, deps({ engine: true, code: gone.toUpperCase() })), 'ours');
    assert.equal(await engineOwner(8765, ENGINE_URL, gone, deps({ engine: true, code: real })), 'other');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
