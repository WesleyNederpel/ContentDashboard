import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:net';
import { portOwner } from '../../shell/ports.ts';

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
