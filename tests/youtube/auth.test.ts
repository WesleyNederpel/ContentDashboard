import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { SecretStore, type Protector } from '../../src/twitch/secrets.ts';
import { AuthError } from '../../src/twitch/auth.ts';
import type { YouTubeSecrets } from '../../src/youtube/secrets.ts';
import { YouTubeAuth, YOUTUBE_SCOPE, YOUTUBE_REDIRECT_URI } from '../../src/youtube/auth.ts';
import { loadConfig } from '../../src/config.ts';
import type { Logger } from '../../src/log.ts';

const CLIENT_SECRET = 'client-secret-XYZ';
const b64: Protector = {
  async protect(p) {
    return Buffer.from(Buffer.from(p).toString('base64'));
  },
  async unprotect(d) {
    return Buffer.from(d.toString(), 'base64').toString();
  },
};

interface Call {
  url: string;
  method: string;
  body: string;
  auth: string | null;
  type: string | null;
}
type Reply = { status: number; json?: unknown } | Error;
type Handler = (c: Call) => Reply | Promise<Reply>;

function harness(handlers: Handler[], initial: YouTubeSecrets | null, startMs = Date.parse('2026-03-01T12:00:00Z')) {
  const dir = mkdtempSync(join(tmpdir(), 'yt-auth-'));
  const store = new SecretStore<YouTubeSecrets>(join(dir, 'youtube.bin'), b64);
  const calls: Call[] = [];
  const lines: string[] = [];
  let nowMs = startMs;
  const push = (m: string, meta?: Record<string, unknown>) => lines.push(`${m} ${JSON.stringify(meta ?? {})}`);
  const log: Logger = { info: push, warn: push, error: push };
  const queue = [...handlers];
  const fakeFetch = (async (input: string | URL | Request, init?: RequestInit) => {
    const headers = new Headers(init?.headers);
    const call: Call = {
      url: String(input),
      method: init?.method ?? 'GET',
      body: String(init?.body ?? ''),
      auth: headers.get('authorization'),
      type: headers.get('content-type'),
    };
    calls.push(call);
    const h = queue.shift();
    if (!h) throw new Error('unexpected fetch ' + call.url);
    const r = await h(call);
    if (r instanceof Error) throw r;
    return new Response(r.json === undefined ? null : JSON.stringify(r.json), { status: r.status });
  }) as typeof fetch;
  const config = { ...loadConfig({ STREAM_CREDITS_DATA_DIR: dir }), youtubeSecretsPath: join(dir, 'youtube.bin') };
  const auth = new YouTubeAuth({ secrets: store, fetch: fakeFetch, log, config, now: () => new Date(nowMs) });
  return {
    auth,
    store,
    calls,
    lines,
    config,
    advance: (ms: number) => void (nowMs += ms),
    ready: async () => {
      if (initial) await store.save(initial);
      return auth.init();
    },
  };
}

const CREDS = { clientId: 'cid', clientSecret: CLIENT_SECRET };
const tokenOk = (extra: Record<string, unknown> = {}): Handler => () => ({
  status: 200,
  json: { access_token: 'at-1', refresh_token: 'rt-1', expires_in: 3600, ...extra },
});
const channelOk = (title = 'Mijn Kanaal'): Handler => () => ({
  status: 200,
  json: { items: [{ snippet: { title } }] },
});
const stateOf = (url: string) => new URL(url).searchParams.get('state')!;

test('init: no file -> not_configured; no refresh token -> needs_login; refresh token -> ok without network', async () => {
  const a = harness([], null);
  assert.equal(await a.ready(), 'not_configured');
  assert.throws(() => a.auth.loginUrl(), AuthError);
  const b = harness([], CREDS);
  assert.equal(await b.ready(), 'needs_login');
  const c = harness([], { ...CREDS, refreshToken: 'rt', channelTitle: 'K' });
  assert.equal(await c.ready(), 'ok');
  assert.equal(c.calls.length, 0);
});

test('init: an unreadable file -> error with one log line', async () => {
  const h = harness([], null);
  writeFileSync(h.config.youtubeSecretsPath, 'not base64 !!!');
  assert.equal(await h.auth.init(), 'error');
  assert.equal(h.lines.length, 1);
  assert.ok(!h.lines[0]!.includes('not base64'));
});

test('loginUrl has scope, offline access, consent prompt, redirect and a random state', async () => {
  const h = harness([], CREDS);
  await h.ready();
  const u = new URL(h.auth.loginUrl());
  assert.equal(`${u.origin}${u.pathname}`, h.config.googleOauthUrl);
  assert.equal(u.searchParams.get('client_id'), 'cid');
  assert.equal(u.searchParams.get('scope'), 'https://www.googleapis.com/auth/youtube.readonly');
  assert.equal(YOUTUBE_SCOPE, 'https://www.googleapis.com/auth/youtube.readonly');
  assert.equal(u.searchParams.get('access_type'), 'offline');
  assert.equal(u.searchParams.get('prompt'), 'consent');
  assert.equal(u.searchParams.get('response_type'), 'code');
  assert.equal(u.searchParams.get('redirect_uri'), 'http://localhost:4790/auth/youtube/callback');
  assert.equal(YOUTUBE_REDIRECT_URI, 'http://localhost:4790/auth/youtube/callback');
  assert.match(stateOf(u.toString()), /^[0-9a-f]{64}$/);
  assert.notEqual(stateOf(h.auth.loginUrl()), stateOf(u.toString()));
});

test('callback: unknown, reused and expired state are rejected without network', async () => {
  const h = harness([tokenOk(), channelOk()], CREDS);
  await h.ready();
  const bad = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state: 'nope' }));
  assert.equal(bad.ok, false);
  const state = stateOf(h.auth.loginUrl());
  const ok = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state }));
  assert.equal(ok.ok, true);
  const reused = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state }));
  assert.equal(reused.ok, false);
  const old = stateOf(h.auth.loginUrl());
  h.advance(10 * 60 * 1000 + 1);
  const expired = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state: old }));
  assert.equal(expired.ok, false);
  assert.equal(h.calls.length, 2);
});

test('successful exchange persists the refresh token and channel, returns the channel', async () => {
  const h = harness([tokenOk(), channelOk('Mijn <Kanaal>')], CREDS);
  await h.ready();
  const state = stateOf(h.auth.loginUrl());
  const r = await h.auth.handleCallback(new URLSearchParams({ code: 'the-code', state }));
  assert.deepEqual(r, { ok: true, channel: 'Mijn <Kanaal>' });
  assert.equal(h.auth.state, 'ok');
  const [tok, ch] = h.calls;
  assert.equal(tok!.url, h.config.googleTokenUrl);
  assert.equal(tok!.method, 'POST');
  assert.equal(tok!.type, 'application/x-www-form-urlencoded');
  const body = new URLSearchParams(tok!.body);
  assert.equal(body.get('grant_type'), 'authorization_code');
  assert.equal(body.get('code'), 'the-code');
  assert.equal(body.get('client_secret'), CLIENT_SECRET);
  assert.equal(body.get('redirect_uri'), YOUTUBE_REDIRECT_URI);
  assert.equal(ch!.url, `${h.config.youtubeApiUrl}/channels?part=snippet&mine=true`);
  assert.equal(ch!.auth, 'Bearer at-1');
  assert.deepEqual(await h.store.load(), { ...CREDS, refreshToken: 'rt-1', channelTitle: 'Mijn <Kanaal>' });
  assert.equal(await h.auth.accessToken(), 'at-1');
  assert.equal(h.calls.length, 2);
  const all = h.lines.join('\n');
  for (const secret of ['at-1', 'rt-1', 'the-code', CLIENT_SECRET, 'Kanaal']) assert.ok(!all.includes(secret), secret);
});

test('callback without refresh_token in the response fails with a Dutch reason and a warn', async () => {
  const h = harness([tokenOk({ refresh_token: undefined })], CREDS);
  await h.ready();
  const r = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state: stateOf(h.auth.loginUrl()) }));
  assert.equal(r.ok, false);
  assert.match((r as { reason: string }).reason, /\S/);
  assert.equal(h.auth.state, 'needs_login');
  assert.equal(h.lines.length, 1);
  assert.deepEqual(await h.store.load(), CREDS);
});

test('callback: user denied, rejected code, network error', async () => {
  const h = harness([() => ({ status: 400, json: { error: 'invalid_grant' } }), () => new TypeError('fetch failed')], CREDS);
  await h.ready();
  const denied = await h.auth.handleCallback(new URLSearchParams({ error: 'access_denied', state: stateOf(h.auth.loginUrl()) }));
  assert.equal(denied.ok, false);
  const rejected = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state: stateOf(h.auth.loginUrl()) }));
  assert.equal(rejected.ok, false);
  const net = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state: stateOf(h.auth.loginUrl()) }));
  assert.equal(net.ok, false);
  assert.equal(h.calls.length, 2);
});

test('callback with no channel found: login still succeeds and the refresh token is kept', async () => {
  const h = harness([tokenOk(), () => ({ status: 200, json: { items: [] } })], CREDS);
  await h.ready();
  const r = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state: stateOf(h.auth.loginUrl()) }));
  assert.equal(r.ok, true);
  assert.equal((await h.store.load())?.refreshToken, 'rt-1');
});

test('accessToken refreshes on first use, then reuses until < 60 s left', async () => {
  const h = harness(
    [
      () => ({ status: 200, json: { access_token: 'at-a', expires_in: 3600 } }),
      () => ({ status: 200, json: { access_token: 'at-b', expires_in: 3600 } }),
    ],
    { ...CREDS, refreshToken: 'rt', channelTitle: 'K' },
  );
  await h.ready();
  assert.equal(await h.auth.accessToken(), 'at-a');
  const body = new URLSearchParams(h.calls[0]!.body);
  assert.equal(body.get('grant_type'), 'refresh_token');
  assert.equal(body.get('refresh_token'), 'rt');
  h.advance(3000 * 1000);
  assert.equal(await h.auth.accessToken(), 'at-a');
  h.advance(541 * 1000);
  assert.equal(await h.auth.accessToken(), 'at-b');
  assert.equal(h.calls.length, 2);
});

test('concurrent accessToken calls share one refresh', async () => {
  const h = harness([() => ({ status: 200, json: { access_token: 'at-a', expires_in: 3600 } })], { ...CREDS, refreshToken: 'rt' });
  await h.ready();
  const [a, b] = await Promise.all([h.auth.accessToken(), h.auth.accessToken()]);
  assert.equal(a, 'at-a');
  assert.equal(b, 'at-a');
  assert.equal(h.calls.length, 1);
});

test('refresh: invalid_grant -> needs_login, token removed, one error log without tokens', async () => {
  const h = harness([() => ({ status: 400, json: { error: 'invalid_grant' } })], { ...CREDS, refreshToken: 'rt-secret', channelTitle: 'K' });
  await h.ready();
  await assert.rejects(h.auth.accessToken(), AuthError);
  assert.equal(h.auth.state, 'needs_login');
  assert.deepEqual(await h.store.load(), { ...CREDS, channelTitle: 'K' });
  assert.equal(h.lines.length, 1);
  assert.match(h.lines[0]!, /YouTube login expired; open \/auth\/youtube to log in again/);
  assert.ok(!h.lines[0]!.includes('rt-secret'));
});

test('refresh: network error -> error state (transient), retried on the next call', async () => {
  const h = harness(
    [() => new TypeError('fetch failed'), () => ({ status: 200, json: { access_token: 'at-a', expires_in: 3600 } })],
    { ...CREDS, refreshToken: 'rt' },
  );
  await h.ready();
  await assert.rejects(h.auth.accessToken(), AuthError);
  assert.equal(h.auth.state, 'error');
  assert.equal((await h.store.load())?.refreshToken, 'rt');
  assert.equal(await h.auth.accessToken(), 'at-a');
  assert.equal(h.auth.state, 'ok');
});

test('accessToken throws AuthError when login is needed', async () => {
  const h = harness([], CREDS);
  await h.ready();
  await assert.rejects(h.auth.accessToken(), AuthError);
});

test('a token response without expires_in is treated as valid for an hour, not refreshed on every call', async () => {
  const h = harness(
    [
      () => ({ status: 200, json: { access_token: 'at-a' } }),
      () => ({ status: 200, json: { access_token: 'at-b' } }),
    ],
    { ...CREDS, refreshToken: 'rt' },
  );
  await h.ready();
  assert.equal(await h.auth.accessToken(), 'at-a');
  assert.equal(await h.auth.accessToken(), 'at-a');
  h.advance(3000 * 1000);
  assert.equal(await h.auth.accessToken(), 'at-a');
  assert.equal(h.calls.length, 1);
  h.advance(541 * 1000);
  assert.equal(await h.auth.accessToken(), 'at-b');
});

test('reload picks up a youtube.bin written by setup while the app runs (not_configured -> needs_login)', async () => {
  const h = harness([], null);
  assert.equal(await h.ready(), 'not_configured');
  await h.store.save(CREDS);
  assert.equal(await h.auth.reload(), 'needs_login');
  assert.equal(h.auth.state, 'needs_login');
  assert.equal(new URL(h.auth.loginUrl()).searchParams.get('client_id'), 'cid');
});

test('reload with a new client drops the old client and token; the login saves the new client', async () => {
  const h = harness(
    [
      () => ({ status: 200, json: { access_token: 'at-old', expires_in: 3600 } }),
      tokenOk({ access_token: 'at-new', refresh_token: 'rt-new' }),
      channelOk('Nieuw'),
    ],
    { clientId: 'old-cid', clientSecret: 'old-secret', refreshToken: 'rt-old', channelTitle: 'Oud' },
  );
  await h.ready();
  assert.equal(await h.auth.accessToken(), 'at-old');
  // What `npm run setup:youtube` writes for a different client: no tokens kept.
  await h.store.save({ clientId: 'new-cid', clientSecret: 'new-secret' });
  assert.equal(await h.auth.reload(), 'needs_login');
  await assert.rejects(h.auth.accessToken(), AuthError);
  const url = h.auth.loginUrl();
  assert.equal(new URL(url).searchParams.get('client_id'), 'new-cid');
  const r = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state: stateOf(url) }));
  assert.equal(r.ok, true);
  const exchange = new URLSearchParams(h.calls[1]!.body);
  assert.equal(exchange.get('client_id'), 'new-cid');
  assert.equal(exchange.get('client_secret'), 'new-secret');
  const saved = await h.store.load();
  assert.equal(saved?.clientId, 'new-cid');
  assert.equal(saved?.clientSecret, 'new-secret');
  assert.equal(saved?.refreshToken, 'rt-new');
});

test('reload of an unchanged file keeps the current access token (no extra refresh)', async () => {
  const h = harness([() => ({ status: 200, json: { access_token: 'at-a', expires_in: 3600 } })], { ...CREDS, refreshToken: 'rt' });
  await h.ready();
  assert.equal(await h.auth.accessToken(), 'at-a');
  assert.equal(await h.auth.reload(), 'ok');
  assert.equal(await h.auth.accessToken(), 'at-a');
  assert.equal(h.calls.length, 1);
});

test("reload waits for a running refresh, so the old client's token does not survive a client change", async () => {
  let release!: () => void;
  const held = new Promise<void>((r) => (release = r));
  const h = harness(
    [
      async () => {
        await held;
        return { status: 200, json: { access_token: 'at-old', expires_in: 3600 } };
      },
    ],
    { clientId: 'old-cid', clientSecret: 'old-secret', refreshToken: 'rt-old', channelTitle: 'Oud' },
  );
  await h.ready();
  const first = h.auth.accessToken(); // refresh with the old client is now in flight
  await new Promise((r) => setImmediate(r));
  await h.store.save({ clientId: 'new-cid', clientSecret: 'new-secret' });
  const reloaded = h.auth.reload();
  // Long enough for reload to read youtube.bin, unless it waits for the refresh first.
  await new Promise((r) => setTimeout(r, 50));
  release();
  assert.equal(await first, 'at-old');
  assert.equal(await reloaded, 'needs_login');
  assert.equal(h.auth.state, 'needs_login');
  await assert.rejects(h.auth.accessToken(), AuthError);
});

test('invalidate drops the access token, so the next call refreshes', async () => {
  const h = harness(
    [
      () => ({ status: 200, json: { access_token: 'at-a', expires_in: 3600 } }),
      () => ({ status: 200, json: { access_token: 'at-b', expires_in: 3600 } }),
    ],
    { ...CREDS, refreshToken: 'rt' },
  );
  await h.ready();
  assert.equal(await h.auth.accessToken(), 'at-a');
  h.auth.invalidate();
  assert.equal(await h.auth.accessToken(), 'at-b');
  assert.equal(h.calls.length, 2);
});
