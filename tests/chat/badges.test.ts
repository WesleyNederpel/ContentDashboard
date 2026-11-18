import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Logger } from '../../src/log.ts';
import { BadgeCache } from '../../src/chat/badges.ts';

const HELIX = 'https://helix.test/helix';
const TOKEN = 'access-token-ABC';
const CDN = 'https://static-cdn.jtvnw.net/badges/v1';

const set = (set_id: string, versions: Array<{ id: string; url: string; title: string }>) => ({
  set_id,
  versions: versions.map((v) => ({
    id: v.id,
    image_url_1x: v.url + '/1',
    image_url_2x: v.url + '/2',
    image_url_4x: v.url + '/3',
    title: v.title,
  })),
});

function setup(
  routes: Record<string, () => { status: number; body?: unknown }>,
  auth: { clientId: string | null; userId: string | null; token?: () => Promise<string> } = {
    clientId: 'cid',
    userId: '1001',
  },
) {
  const calls: Array<{ url: string; headers: Record<string, string> }> = [];
  const warns: Array<{ msg: string; meta?: Record<string, unknown> }> = [];
  const log: Logger = {
    info() {},
    warn: (msg, meta) => warns.push({ msg, meta }),
    error() {},
  };
  const fetchFn = (async (url: string, init?: { headers?: Record<string, string> }) => {
    calls.push({ url, headers: init?.headers ?? {} });
    const route = routes[url];
    if (!route) throw new Error('unexpected ' + url);
    const r = route();
    return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
  }) as unknown as typeof fetch;
  const cache = new BadgeCache({
    auth: {
      clientId: auth.clientId,
      userId: auth.userId,
      accessToken: auth.token ?? (async () => TOKEN),
    },
    fetch: fetchFn,
    log,
    helixUrl: HELIX,
  });
  return { cache, calls, warns };
}

const GLOBAL = `${HELIX}/chat/badges/global`;
const CHANNEL = `${HELIX}/chat/badges?broadcaster_id=1001`;

test('resolves a global badge using 4x image and title, with auth headers', async () => {
  const { cache, calls } = setup({
    [GLOBAL]: () => ({ status: 200, body: { data: [set('moderator', [{ id: '1', url: `${CDN}/mod`, title: 'Moderator' }])] } }),
    [CHANNEL]: () => ({ status: 200, body: { data: [] } }),
  });
  await cache.load();
  assert.deepEqual(cache.resolve('moderator', '1'), { url: `${CDN}/mod/3`, title: 'Moderator' });
  assert.equal(cache.resolve('moderator', '2'), null);
  assert.equal(calls[0]!.headers['authorization'], `Bearer ${TOKEN}`);
  assert.equal(calls[0]!.headers['client-id'], 'cid');
});

test('channel badge overrides global with the same set and id', async () => {
  const { cache } = setup({
    [GLOBAL]: () => ({ status: 200, body: { data: [set('subscriber', [{ id: '0', url: `${CDN}/g`, title: 'Global' }])] } }),
    [CHANNEL]: () => ({ status: 200, body: { data: [set('subscriber', [{ id: '0', url: `${CDN}/c`, title: 'Channel' }])] } }),
  });
  await cache.load();
  assert.deepEqual(cache.resolve('subscriber', '0'), { url: `${CDN}/c/3`, title: 'Channel' });
});

test('non-CDN urls are dropped', async () => {
  const { cache } = setup({
    [GLOBAL]: () => ({ status: 200, body: { data: [set('evil', [{ id: '1', url: 'https://evil.test/x', title: 'Evil' }])] } }),
    [CHANNEL]: () => ({ status: 200, body: { data: [] } }),
  });
  await cache.load();
  assert.equal(cache.resolve('evil', '1'), null);
});

test('a 500 on one call keeps the other set and logs one warn without url or token', async () => {
  const { cache, warns } = setup({
    [GLOBAL]: () => ({ status: 500 }),
    [CHANNEL]: () => ({ status: 200, body: { data: [set('subscriber', [{ id: '0', url: `${CDN}/c`, title: 'Channel' }])] } }),
  });
  await cache.load();
  assert.equal(cache.resolve('subscriber', '0')?.title, 'Channel');
  assert.equal(warns.length, 1);
  const text = JSON.stringify(warns[0]);
  assert.ok(text.includes('500'));
  assert.ok(!text.includes('helix.test') && !text.includes(TOKEN) && !text.includes('Channel'));
});

test('resolve before load returns null and works detached', () => {
  const { cache } = setup({});
  const { resolve } = cache;
  assert.equal(resolve('moderator', '1'), null);
});

test('a second load replaces the data', async () => {
  let title = 'One';
  const { cache } = setup({
    [GLOBAL]: () => ({ status: 200, body: { data: [set('vip', [{ id: '1', url: `${CDN}/v`, title }])] } }),
    [CHANNEL]: () => ({ status: 200, body: { data: [] } }),
  });
  await cache.load();
  assert.equal(cache.resolve('vip', '1')?.title, 'One');
  title = 'Two';
  await cache.load();
  assert.equal(cache.resolve('vip', '1')?.title, 'Two');
});

test('missing ids or a throwing accessToken log one warn and keep existing data', async () => {
  const a = setup({}, { clientId: null, userId: '1001' });
  await a.cache.load();
  assert.equal(a.warns.length, 1);
  assert.equal(a.calls.length, 0);

  const b = setup({}, { clientId: 'cid', userId: '1001', token: async () => { throw new Error('no token'); } });
  await b.cache.load();
  assert.equal(b.warns.length, 1);
  assert.equal(b.calls.length, 0);
});

test('failures (500, throwing fetch, malformed 200) keep previously loaded badges', async () => {
  const mode = { v: 'ok' as 'ok' | '500' | 'throw' | 'empty' | 'null' | 'string' };
  const ok = { data: [set('vip', [{ id: '1', url: `${CDN}/v`, title: 'Vip' }])] };
  const route = () => {
    if (mode.v === 'throw') throw new Error('boom');
    if (mode.v === '500') return { status: 500 };
    if (mode.v === 'empty') return { status: 200, body: {} };
    if (mode.v === 'null') return { status: 200, body: { data: null } };
    if (mode.v === 'string') return { status: 200, body: { data: 'x' } };
    return { status: 200, body: ok };
  };
  const { cache, warns } = setup({ [GLOBAL]: route, [CHANNEL]: () => ({ status: 200, body: { data: [] } }) });
  await cache.load();
  assert.equal(cache.resolve('vip', '1')?.title, 'Vip');
  for (const m of ['500', 'throw', 'empty', 'null', 'string'] as const) {
    mode.v = m;
    const before = warns.length;
    await cache.load();
    assert.equal(warns.length, before + 1, m);
    assert.equal(cache.resolve('vip', '1')?.title, 'Vip', m);
  }
});
