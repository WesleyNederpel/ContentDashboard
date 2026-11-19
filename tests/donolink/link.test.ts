import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DonoLinkLink, REQUIRED_SCOPES, type DonoLinkSecrets } from '../../src/donolink/link.ts';
import { DonoLinkError } from '../../src/donolink/client.ts';
import { SecretStore, type Protector } from '../../src/twitch/secrets.ts';
import type { Logger } from '../../src/log.ts';
import { WATERMARK_KEY } from '../../src/donolink/poller.ts';

const KEY = 'dl_live_abc123def456ghi';
const NOW = new Date('2026-11-19T12:00:00.000Z');
const DAY = 86_400_000;

const protector: Protector = {
  async protect(plain) {
    return Buffer.from(Buffer.from(plain, 'utf8').toString('base64'), 'utf8');
  },
  async unprotect(data) {
    return Buffer.from(data.toString('utf8'), 'base64').toString('utf8');
  },
};

type MeOpts = { status?: number; scopes?: string[]; expiresAt?: Date | null; displayName?: string; throws?: boolean };

function meResponse(o: MeOpts): Response {
  const status = o.status ?? 200;
  if (status !== 200) return new Response(JSON.stringify({ error: { code: 'x' } }), { status });
  const expires = o.expiresAt === undefined ? new Date(NOW.getTime() + 90 * DAY) : o.expiresAt;
  return new Response(
    JSON.stringify({
      data: {
        id: 'u1',
        username: 'streamer',
        display_name: o.displayName ?? 'Streamer',
        scopes: o.scopes ?? ['activity:read', 'donations:read'],
        key: { prefix: 'dl_live_123456789', expires_at: expires ? expires.toISOString() : null },
      },
    }),
    { status: 200 },
  );
}

function setup(initial: MeOpts = {}, opts: { removeFails?: boolean } = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'dl-link-'));
  const path = join(dir, 'donolink.bin');
  const store = new SecretStore<DonoLinkSecrets>(path, protector);
  const next: { me: MeOpts } = { me: initial };
  const sent: { url: string; auth: string | null; signal: AbortSignal | null }[] = [];
  const fetchFn = (async (url: string, init?: RequestInit) => {
    const headers = init?.headers as Record<string, string> | undefined;
    sent.push({ url: String(url), auth: headers?.authorization ?? null, signal: init?.signal ?? null });
    if (next.me.throws) throw new TypeError('down');
    return meResponse(next.me);
  }) as unknown as typeof fetch;
  const lines: string[] = [];
  const push = (m: string, meta?: Record<string, unknown>) => lines.push(m + (meta ? JSON.stringify(meta) : ''));
  const log: Logger = { info: push, warn: push, error: push };
  let removed = 0;
  const state = new Map<string, string>();
  const link = new DonoLinkLink({
    secrets: store,
    state: { setState: (k: string, v: string) => void state.set(k, v) },
    fetch: fetchFn,
    apiUrl: 'https://x.test/api/v1',
    log,
    now: () => NOW,
    removeFile: async () => {
      removed++;
      if (opts.removeFails) throw new Error('locked');
    },
  });
  return {
    link, store, next, sent, lines, path, push, state,
    removed: () => removed,
    cleanup: () => rmSync(dir, { recursive: true, force: true }),
  };
}

const stored = (over: Partial<DonoLinkSecrets> = {}): DonoLinkSecrets => ({
  key: KEY, username: 'streamer', displayName: 'Streamer', keyPrefix: 'dl_live_123456789', expiresAt: null, ...over,
});

test('saveKey trims, checks /me, stores and connects', async () => {
  const t = setup();
  try {
    assert.equal(t.link.state, 'not_configured');
    assert.deepEqual(await t.link.saveKey(`  ${KEY}\n`), { ok: true });
    assert.equal(t.sent.length, 1);
    assert.equal(t.sent[0].auth, `Bearer ${KEY}`);
    assert.equal(t.link.state, 'connected');
    assert.equal(t.link.info.name, 'Streamer');
    assert.equal(t.link.info.keyPrefix, 'dl_live_123456789…');
    assert.equal(t.link.key, KEY);
    assert.equal((await t.store.load())?.key, KEY);
  } finally { t.cleanup(); }
});

test('saveKey rejects a malformed key without a request', async () => {
  const t = setup();
  try {
    for (const bad of ['hallo', 'dl_short', 'dl_' + 'a'.repeat(200)]) {
      assert.deepEqual(await t.link.saveKey(bad), { ok: false, status: 400, error: 'Dit lijkt geen DonoLink-sleutel.' });
    }
    assert.equal(t.sent.length, 0);
    assert.equal(t.link.state, 'not_configured');
  } finally { t.cleanup(); }
});

test('saveKey with 401 reports invalid key, stores nothing, keeps state', async () => {
  const t = setup({ status: 401 });
  try {
    assert.deepEqual(await t.link.saveKey(KEY), { ok: false, status: 400, error: 'Sleutel ongeldig of verlopen.' });
    assert.equal(await t.store.load(), null);
    assert.equal(t.link.state, 'not_configured');
    assert.equal(t.link.key, null);
  } finally { t.cleanup(); }
});

test('saveKey with missing scopes lists them and stores nothing', async () => {
  const t = setup({ scopes: ['activity:read'] });
  try {
    assert.deepEqual(await t.link.saveKey(KEY), { ok: false, status: 400, error: 'Sleutel mist rechten: donations:read' });
    assert.equal(await t.store.load(), null);
    assert.equal(t.link.state, 'not_configured');
  } finally { t.cleanup(); }
});

test('saveKey with network error gives 502', async () => {
  const t = setup({ throws: true });
  try {
    assert.deepEqual(await t.link.saveKey(KEY), {
      ok: false, status: 502, error: 'DonoLink niet bereikbaar. Probeer het later opnieuw.',
    });
    assert.equal(await t.store.load(), null);
  } finally { t.cleanup(); }
});

test('failed saveKey leaves a working connection untouched', async () => {
  const t = setup();
  try {
    await t.link.saveKey(KEY);
    t.next.me = { status: 401 };
    const r = await t.link.saveKey('dl_live_otherkey000000');
    assert.equal(r.ok, false);
    assert.equal(t.link.state, 'connected');
    assert.equal(t.link.key, KEY);
  } finally { t.cleanup(); }
});

test('saveKey without a previous key resets the watermark to now (a re-link imports nothing older)', async () => {
  const t = setup();
  try {
    t.state.set(WATERMARK_KEY, '2026-11-01T00:00:00.000Z');
    await t.link.saveKey(KEY);
    assert.equal(t.state.get(WATERMARK_KEY), NOW.toISOString());
    t.state.set(WATERMARK_KEY, '2026-11-19T11:00:00.000Z');
    await t.link.removeKey();
    await t.link.saveKey(KEY);
    assert.equal(t.state.get(WATERMARK_KEY), NOW.toISOString(), 're-link after removal');
  } finally { t.cleanup(); }
});

test('replacing a stored key keeps the watermark', async () => {
  const t = setup();
  try {
    await t.link.saveKey(KEY);
    t.state.set(WATERMARK_KEY, '2026-11-19T11:30:00.000Z');
    assert.deepEqual(await t.link.saveKey('dl_live_otherkey000000'), { ok: true });
    assert.equal(t.state.get(WATERMARK_KEY), '2026-11-19T11:30:00.000Z');
  } finally { t.cleanup(); }
});

test('a failed saveKey does not touch the watermark', async () => {
  const t = setup({ status: 401 });
  try {
    t.state.set(WATERMARK_KEY, '2026-11-01T00:00:00.000Z');
    await t.link.saveKey(KEY);
    assert.equal(t.state.get(WATERMARK_KEY), '2026-11-01T00:00:00.000Z');
  } finally { t.cleanup(); }
});

test('every /me request carries a timeout signal (saveKey and recheck)', async () => {
  const t = setup();
  try {
    await t.link.saveKey(KEY);
    await t.link.recheck();
    assert.equal(t.sent.length, 2);
    for (const s of t.sent) {
      assert.ok(s.signal instanceof AbortSignal, 'signal passed');
      assert.equal(s.signal.aborted, false);
    }
  } finally { t.cleanup(); }
});

test('expiry within 14 days is expiring, beyond is connected', async () => {
  const exp = new Date(NOW.getTime() + 10 * DAY + 3600_000);
  const t = setup({ expiresAt: exp });
  try {
    await t.link.saveKey(KEY);
    assert.equal(t.link.state, 'expiring');
    assert.equal(t.link.info.daysLeft, 10);
    assert.equal(t.link.info.expiresAt, exp.toISOString());
    assert.equal(t.link.key, KEY);
  } finally { t.cleanup(); }
  const u = setup({ expiresAt: new Date(NOW.getTime() + 20 * DAY) });
  try {
    await u.link.saveKey(KEY);
    assert.equal(u.link.state, 'connected');
    assert.equal(u.link.info.daysLeft, 20);
  } finally { u.cleanup(); }
  const v = setup({ expiresAt: null });
  try {
    await v.link.saveKey(KEY);
    assert.equal(v.link.state, 'connected');
    assert.equal(v.link.info.daysLeft, null);
    assert.equal(v.link.info.expiresAt, null);
  } finally { v.cleanup(); }
});

test('blank display name falls back to username', async () => {
  const t = setup({ displayName: '  ' });
  try {
    await t.link.saveKey(KEY);
    assert.equal(t.link.info.name, 'streamer');
  } finally { t.cleanup(); }
});

test('init without a stored key is not_configured and makes no request', async () => {
  const t = setup();
  try {
    await t.link.init();
    assert.equal(t.link.state, 'not_configured');
    assert.equal(t.sent.length, 0);
  } finally { t.cleanup(); }
});

test('init exposes checking before /me answers', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'dl-link-'));
  try {
    const store = new SecretStore<DonoLinkSecrets>(join(dir, 'd.bin'), protector);
    await store.save(stored());
    let release: (r: Response) => void = () => {};
    const link = new DonoLinkLink({
      secrets: store,
      state: { setState() {} },
      fetch: (() => new Promise<Response>((res) => { release = res; })) as unknown as typeof fetch,
      apiUrl: 'https://x.test',
      log: { info() {}, warn() {}, error() {} },
      now: () => NOW,
      removeFile: async () => {},
    });
    const p = link.init();
    while (link.state === 'not_configured') await new Promise((r) => setImmediate(r));
    await new Promise((r) => setImmediate(r));
    assert.equal(link.state, 'checking');
    assert.equal(link.key, null);
    release(meResponse({}));
    await p;
    assert.equal(link.state, 'connected');
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('init with a network failure keeps the key and recovers on report ok', async () => {
  const t = setup({ throws: true });
  try {
    await t.store.save(stored());
    await t.link.init();
    assert.equal(t.link.state, 'error');
    assert.equal(t.link.key, KEY);
    t.link.report('ok');
    assert.equal(t.link.state, 'connected');
  } finally { t.cleanup(); }
});

test('init with 401 is invalid_key with no key; missing scopes is missing_scopes', async () => {
  const t = setup({ status: 401 });
  try {
    await t.store.save(stored());
    await t.link.init();
    assert.equal(t.link.state, 'invalid_key');
    assert.equal(t.link.key, null);
  } finally { t.cleanup(); }
  const u = setup({ scopes: ['activity:read'] });
  try {
    await u.store.save(stored());
    await u.link.init();
    assert.equal(u.link.state, 'missing_scopes');
    assert.deepEqual(u.link.info.missingScopes, ['donations:read']);
    assert.equal(u.link.key, null);
  } finally { u.cleanup(); }
});

test('init with an unreadable secrets file is error, warns once, never throws', async () => {
  const t = setup();
  try {
    const bad = new SecretStore<DonoLinkSecrets>(t.path, { ...protector, unprotect: async () => { throw new Error('nope'); } });
    await t.store.save(stored());
    const link = new DonoLinkLink({
      secrets: bad, state: { setState() {} }, fetch: (async () => meResponse({})) as unknown as typeof fetch, apiUrl: 'https://x.test',
      log: { info: (m) => t.push(m), warn: (m) => t.push(m), error: (m) => t.push(m) },
      now: () => NOW, removeFile: async () => {},
    });
    await link.init();
    assert.equal(link.state, 'error');
    assert.equal(link.key, null);
    assert.equal(t.lines.filter((l) => l === 'donolink: secrets unreadable').length, 1);
  } finally { t.cleanup(); }
});

test('report maps error kinds and ignores reports while not_configured', async () => {
  const t = setup();
  try {
    t.link.report('ok');
    assert.equal(t.link.state, 'not_configured');
    await t.link.saveKey(KEY);
    t.link.report(new DonoLinkError('auth', 'a'));
    assert.equal(t.link.state, 'invalid_key');
    assert.equal(t.link.key, null);
    t.link.report('ok');
    assert.equal(t.link.state, 'connected');
    t.link.report(new DonoLinkError('scope', 's'));
    assert.equal(t.link.state, 'missing_scopes');
    assert.deepEqual(t.link.info.missingScopes, ['donations:read']);
    assert.equal(t.link.key, null);
    t.next.me = { scopes: [] };
    await t.link.recheck();
    t.link.report(new DonoLinkError('scope', 's'));
    assert.deepEqual(t.link.info.missingScopes, [...REQUIRED_SCOPES]);
    t.next.me = {};
    await t.link.recheck();
    t.link.report('ok');
    t.link.report(new DonoLinkError('rate_limit', 'r'));
    assert.equal(t.link.state, 'error');
    assert.equal(t.link.key, KEY);
    t.link.report(new DonoLinkError('network', 'n'));
    assert.equal(t.link.state, 'error');
    t.link.report('ok');
    assert.equal(t.link.state, 'connected');
  } finally { t.cleanup(); }
});

test('recheck: no key does nothing; failures map; recovery reconnects', async () => {
  const t = setup();
  try {
    await t.link.recheck();
    assert.equal(t.sent.length, 0);
    assert.equal(t.link.state, 'not_configured');
    await t.link.saveKey(KEY);
    t.next.me = { throws: true };
    await t.link.recheck();
    assert.equal(t.link.state, 'error');
    assert.equal(t.link.key, KEY);
    t.next.me = { status: 401 };
    await t.link.recheck();
    assert.equal(t.link.state, 'invalid_key');
    t.next.me = { scopes: [] };
    await t.link.recheck();
    assert.equal(t.link.state, 'missing_scopes');
    assert.deepEqual(t.link.info.missingScopes, [...REQUIRED_SCOPES]);
    t.next.me = {};
    await t.link.recheck();
    assert.equal(t.link.state, 'connected');
    assert.deepEqual(t.link.info.missingScopes, []);
  } finally { t.cleanup(); }
});

test('removeKey clears everything and calls removeFile, even when it throws', async () => {
  const t = setup({}, { removeFails: true });
  try {
    await t.link.saveKey(KEY);
    await t.link.removeKey();
    assert.equal(t.link.state, 'not_configured');
    assert.equal(t.link.key, null);
    assert.equal(t.link.info.name, null);
    assert.equal(t.link.info.keyPrefix, null);
    assert.equal(t.removed(), 1);
  } finally { t.cleanup(); }
});

test('no log line ever contains the key', async () => {
  const t = setup();
  try {
    await t.link.saveKey(KEY);
    t.next.me = { throws: true };
    await t.link.recheck();
    t.next.me = { status: 401 };
    await t.link.recheck();
    t.next.me = {};
    await t.link.saveKey(KEY);
    t.link.report(new DonoLinkError('http', 'h'));
    await t.link.removeKey();
    await t.store.save(stored());
    await t.link.init();
    assert.ok(t.lines.length > 0);
    for (const l of t.lines) assert.ok(!l.includes(KEY) && !l.includes('abc123def456'), l);
  } finally { t.cleanup(); }
});

test('removeKey during a pending refresh save never resurrects the file', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'dl-link-'));
  try {
    const path = join(dir, 'donolink.bin');
    let gate: Promise<void> | null = null;
    let open: () => void = () => {};
    const gated: Protector = {
      protect: async (plain) => {
        if (gate) await gate;
        return protector.protect(plain);
      },
      unprotect: protector.unprotect,
    };
    const store = new SecretStore<DonoLinkSecrets>(path, gated);
    let name = 'Streamer';
    const link = new DonoLinkLink({
      secrets: store,
      state: { setState() {} },
      fetch: (async () => meResponse({ displayName: name })) as unknown as typeof fetch,
      apiUrl: 'https://x.test',
      log: { info() {}, warn() {}, error() {} },
      now: () => NOW,
      removeFile: async () => rmSync(path, { force: true }),
    });
    await link.saveKey(KEY);
    assert.ok(existsSync(path));
    name = 'Renamed';
    gate = new Promise<void>((r) => { open = r; });
    const re = link.recheck();
    await new Promise((r) => setTimeout(r, 20));
    const rm = link.removeKey();
    await new Promise((r) => setTimeout(r, 20));
    open();
    await Promise.all([re, rm]);
    assert.equal(link.state, 'not_configured');
    assert.equal(link.key, null);
    assert.ok(!existsSync(path));
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('init tolerates a stored file with missing fields', async () => {
  const t = setup({ throws: true });
  try {
    await t.store.save({ key: KEY } as unknown as DonoLinkSecrets);
    await t.link.init();
    assert.equal(t.link.state, 'error');
    assert.deepEqual(t.link.info, { name: null, keyPrefix: null, expiresAt: null, daysLeft: null, missingScopes: [] });
    assert.equal(t.link.key, KEY);
  } finally { t.cleanup(); }
});
