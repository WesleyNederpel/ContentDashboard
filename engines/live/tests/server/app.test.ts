import { test, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { request, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { WebSocket } from 'ws';
import { loadConfig } from '../../src/config.ts';
import { Store } from '../../src/db/store.ts';
import type { Logger } from '../../src/log.ts';
import { ChatHub } from '../../src/chat/hub.ts';
import type { ChatMessage } from '../../src/chat/types.ts';
import { SessionManager } from '../../src/domain/sessions.ts';
import { DEFAULT_SETTINGS } from '../../src/domain/settings.ts';
import type { Follower } from '../../src/domain/types.ts';
import { createApp } from '../../src/server/app.ts';
import { StreamDataHub } from '../../src/server/stream-data.ts';
import type { AppStatus } from '../../src/status.ts';
import { AuthError, type TwitchAuth } from '../../src/twitch/auth.ts';
import type { YouTubeAuth } from '../../src/youtube/auth.ts';

const NOW = new Date('2026-11-18T21:00:00.000Z');
const CLIENT_ID = 'client-id-SECRET';
const ACCESS = 'access-token-SECRET';

const cleanups: Array<() => void | Promise<void>> = [];
afterEach(async () => {
  while (cleanups.length) await cleanups.pop()!();
});

async function setup(
  authOver: Partial<Record<string, unknown>> = {},
  ytOver: Partial<Record<string, unknown>> | null = null,
  followers?: (since: Date, until: Date | null) => Promise<Follower[]>,
  donolink?: NonNullable<Parameters<typeof createApp>[0]['donolink']>,
) {
  const dir = mkdtempSync(join(tmpdir(), 'app-test-'));
  const webRoot = join(dir, 'web');
  mkdirSync(webRoot);
  mkdirSync(join(webRoot, 'overlay'));
  writeFileSync(join(webRoot, 'overlay', 'index.html'), '<!doctype html><title>Overlay</title>');
  mkdirSync(join(webRoot, 'chat'));
  writeFileSync(join(webRoot, 'chat', 'index.html'), '<!doctype html><title>Chat</title>');
  mkdirSync(join(webRoot, 'panel'));
  // the real page, so the test sees the asset paths it references; the build puts the assets next to it
  copyFileSync(join(import.meta.dirname, '..', '..', 'web', 'panel', 'index.html'), join(webRoot, 'panel', 'index.html'));
  copyFileSync(join(import.meta.dirname, '..', '..', 'web', 'panel', 'panel.css'), join(webRoot, 'panel', 'panel.css'));
  writeFileSync(join(webRoot, 'panel', 'main.js'), 'export {};');
  writeFileSync(join(dir, 'secret.txt'), 'buiten webRoot');
  const dbPath = join(dir, 'credits.db');
  const store = Store.open(dbPath);
  const lines: string[] = [];
  const push = (m: string, meta?: Record<string, unknown>) => lines.push(`${m} ${JSON.stringify(meta ?? {})}`);
  const log: Logger = { info: push, warn: push, error: push };
  const status: AppStatus = {
    twitch: 'connected',
    twitchLogin: 'wesleynederpel',
    overlayClients: 0,
    chatClients: 0,
    youtube: 'idle',
  };
  const chat = new ChatHub();
  let logins = 0;
  let ytLogins = 0;
  const youtubeAuth =
    ytOver === null
      ? undefined
      : {
          reload: async () => 'needs_login',
          loginUrl: () => 'https://accounts.test/auth?state=abc',
          handleCallback: async (p: URLSearchParams) =>
            p.get('code') === 'good' ? { ok: true, channel: 'Kanaal <b>X</b>' } : { ok: false, reason: 'Google weigerde <b>de</b> poging.' },
          ...ytOver,
        };
  const auth = {
    state: 'ok',
    login: 'wesleynederpel',
    userId: '1001',
    clientId: CLIENT_ID,
    accessToken: async () => ACCESS,
    hasScope: () => false,
    loginUrl: () => 'https://id.test/oauth2/authorize?client_id=x&state=abc',
    handleCallback: async (p: URLSearchParams) =>
      p.get('code') === 'good' ? { ok: true, login: 'wesleynederpel' } : { ok: false, reason: 'Twitch weigerde <b>de</b> inlogpoging.' },
    ...authOver,
  };
  const config = { ...loadConfig({ STREAM_CREDITS_DATA_DIR: dir }), webRoot };
  const streamData = new StreamDataHub({ store, log, latestFollower: async () => null, subTotal: async () => null });
  cleanups.push(() => streamData.stop());
  const server: Server = createApp({
    streamData,
    store,
    auth: auth as unknown as TwitchAuth,
    status,
    config,
    log,
    chat,
    sessions: new SessionManager(store),
    now: () => NOW,
    onTwitchLogin: () => void logins++,
    youtubeAuth: youtubeAuth as unknown as YouTubeAuth | undefined,
    onYouTubeLogin: () => void ytLogins++,
    ...(followers ? { followers } : {}),
    ...(donolink ? { donolink } : {}),
  });
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
  const port = (server.address() as AddressInfo).port;
  cleanups.push(async () => {
    server.closeAllConnections();
    await new Promise((r) => server.close(r));
    store.close();
    rmSync(dir, { recursive: true, force: true });
  });
  return { auth, store, status, chat, port, dbPath, lines, logins: () => logins, ytLogins: () => ytLogins };
}

interface Res {
  status: number;
  headers: Record<string, string | string[] | undefined>;
  body: string;
}
function get(port: number, path: string, headers: Record<string, string> = {}, method = 'GET'): Promise<Res> {
  return new Promise((resolve, reject) => {
    const req = request({ host: '127.0.0.1', port, path, method, headers }, (res) => {
      const chunks: Buffer[] = [];
      res.on('data', (c: Buffer) => chunks.push(c));
      res.on('end', () =>
        resolve({ status: res.statusCode ?? 0, headers: res.headers, body: Buffer.concat(chunks).toString('utf8') }),
      );
    });
    req.on('error', reject);
    req.end();
  });
}

const ORIGIN = (_port: number) => 'http://127.0.0.1:4790';
function send(
  port: number,
  method: string,
  path: string,
  body?: string,
  headers: Record<string, string> = {},
  origin: string | null = ORIGIN(port),
): Promise<Res> {
  return new Promise((resolve, reject) => {
    const h: Record<string, string> = { ...headers };
    if (origin !== null) h.origin = origin;
    if (body !== undefined && h['content-type'] === undefined) h['content-type'] = 'application/json';
    const req = request({ host: '127.0.0.1', port, path, method, headers: h }, (res) => {
      const chunks: Buffer[] = [];
      res.on('data', (c: Buffer) => chunks.push(c));
      res.on('end', () =>
        resolve({ status: res.statusCode ?? 0, headers: res.headers, body: Buffer.concat(chunks).toString('utf8') }),
      );
    });
    req.on('error', reject);
    req.end(body);
  });
}

const waitFor = async (cond: () => boolean) => {
  for (let i = 0; i < 100 && !cond(); i++) await new Promise((r) => setTimeout(r, 10));
  assert.ok(cond(), 'condition not met in time');
};

test('GET /api/credits returns a payload and saves a snapshot', async () => {
  const t = await setup();
  const sid = t.store.openSession('stream_online', new Date('2026-11-18T20:00:00Z'));
  t.store.incrementChat(sid, { id: '2002', login: 'kijker', name: 'Kijker' }, new Date('2026-11-18T20:05:00Z'));
  const res = await get(t.port, '/api/credits');
  assert.equal(res.status, 200);
  assert.match(String(res.headers['content-type']), /application\/json/);
  const payload = JSON.parse(res.body);
  assert.equal(payload.sessionId, sid);
  assert.equal(payload.generatedAt, NOW.toISOString());
  const chatters = payload.sections.find((s: { key: string }) => s.key === 'chatters');
  assert.equal(chatters.rows[0].name, 'Kijker');
  const db = new DatabaseSync(t.dbPath, { readOnly: true });
  try {
    const rows = db.prepare('SELECT session_id, json FROM snapshots').all() as Array<{ session_id: number; json: string }>;
    assert.equal(rows.length, 1);
    assert.equal(rows[0]!.session_id, sid);
    assert.deepEqual(JSON.parse(rows[0]!.json), payload);
  } finally {
    db.close();
  }
});

test('GET /api/credits without a session returns an empty payload and saves no snapshot', async () => {
  const t = await setup();
  const res = await get(t.port, '/api/credits');
  assert.equal(res.status, 200);
  assert.equal(JSON.parse(res.body).sessionId, null);
  const db = new DatabaseSync(t.dbPath, { readOnly: true });
  try {
    assert.equal((db.prepare('SELECT COUNT(*) AS n FROM snapshots').get() as { n: number }).n, 0);
  } finally {
    db.close();
  }
});

test('GET /api/status returns AppStatus plus session summary', async () => {
  const t = await setup();
  let res = await get(t.port, '/api/status');
  assert.equal(res.status, 200);
  assert.deepEqual(JSON.parse(res.body), {
    twitch: 'connected',
    twitchLogin: 'wesleynederpel',
    overlayClients: 0,
    chatClients: 0,
    youtube: 'idle',
    twitchFollowers: false,
    donolink: 'not_configured',
    donolinkInfo: null,
    session: null,
  });

  const sid = t.store.openSession('stream_online', new Date('2026-11-18T20:00:00Z'));
  const a = { id: '1', login: 'a', name: 'A' };
  const b = { id: '2', login: 'b', name: 'B' };
  t.store.incrementChat(sid, a, new Date('2026-11-18T20:01:00Z'));
  t.store.incrementChat(sid, a, new Date('2026-11-18T20:02:00Z'));
  t.store.incrementChat(sid, b, new Date('2026-11-18T20:03:00Z'));
  const ev = (externalId: string, type: 'sub' | 'resub' | 'giftsub' | 'cheer', amount: number) =>
    t.store.insertEvent({
      sessionId: sid,
      source: 'twitch',
      externalId,
      type,
      user: a,
      amount,
      currency: null,
      occurredAt: new Date('2026-11-18T20:10:00Z'),
      raw: {},
    });
  ev('e1', 'sub', 1);
  ev('e2', 'resub', 7);
  ev('e3', 'giftsub', 5);
  ev('e4', 'giftsub', 2);
  ev('e5', 'cheer', 100);
  ev('e6', 'cheer', 50);
  res = await get(t.port, '/api/status');
  const body = JSON.parse(res.body);
  assert.deepEqual(body.session, {
    id: sid,
    startedAt: '2026-11-18T20:00:00.000Z',
    endedAt: null,
    origin: 'stream_online',
    chatters: 2,
    messages: 3,
    subs: 2,
    giftsubs: 7,
    bits: 150,
  });
  assert.ok(!res.body.includes(CLIENT_ID) && !res.body.includes(ACCESS));
});

test('status session summary does not count gifted subs as subs', async () => {
  const t = await setup();
  const sid = t.store.openSession('stream_online', new Date('2026-11-18T20:00:00Z'));
  const a = { id: '1', login: 'a', name: 'A' };
  const base = { sessionId: sid, source: 'twitch' as const, type: 'sub' as const, user: a, amount: 1, currency: null, occurredAt: new Date('2026-11-18T20:10:00Z'), raw: {} };
  t.store.insertEvent({ ...base, externalId: 'own' });
  t.store.insertEvent({ ...base, externalId: 'gift', gifted: true });
  const body = JSON.parse((await get(t.port, '/api/status')).body);
  assert.equal(body.session.subs, 1);
});

test('GET /api/status shows the YouTube chat status and reflects YouTube auth that needs a login', async () => {
  const t = await setup({}, { state: 'ok' });
  t.status.youtube = 'connected';
  t.status.chatClients = 2;
  let body = JSON.parse((await get(t.port, '/api/status')).body);
  assert.equal(body.youtube, 'connected');
  assert.equal(body.chatClients, 2);
  const lost = await setup({}, { state: 'needs_login' });
  lost.status.youtube = 'connected';
  body = JSON.parse((await get(lost.port, '/api/status')).body);
  assert.equal(body.youtube, 'needs_login');
});

test('GET /auth/twitch redirects (302) to auth.loginUrl()', async () => {
  const t = await setup();
  const res = await get(t.port, '/auth/twitch');
  assert.equal(res.status, 302);
  assert.equal(res.headers.location, 'https://id.test/oauth2/authorize?client_id=x&state=abc');
  const broken = await setup({
    loginUrl: () => {
      throw new AuthError('Twitch is not configured');
    },
  });
  const res2 = await get(broken.port, '/auth/twitch');
  assert.equal(res2.status, 400);
  assert.match(res2.body, /setup:twitch/);
});

test('GET /auth/twitch with an unreadable secrets.bin says so in Dutch (not "nog niet ingesteld")', async () => {
  const t = await setup({
    state: 'error',
    clientId: null,
    secretsUnreadable: true,
    loginUrl: () => {
      throw new AuthError('Twitch is not configured');
    },
  });
  const res = await get(t.port, '/auth/twitch');
  assert.equal(res.status, 500);
  assert.match(res.body, /De Twitch-gegevens konden niet worden gelezen\. Draai `npm run setup:twitch` opnieuw\./);
  assert.doesNotMatch(res.body, /nog niet ingesteld/);
});

test('while auth.init is still running, status says connecting and /auth/twitch asks to wait', async () => {
  const t = await setup({
    state: 'not_configured',
    clientId: null,
    starting: true,
    loginUrl: () => {
      throw new AuthError('Twitch is not configured');
    },
  });
  t.status.twitch = 'connecting';
  const status = JSON.parse((await get(t.port, '/api/status')).body);
  assert.equal(status.twitch, 'connecting');
  const res = await get(t.port, '/auth/twitch');
  assert.equal(res.status, 503);
  assert.match(res.body, /Even geduld/);
  assert.doesNotMatch(res.body, /nog niet ingesteld/);
});

test('GET /auth/twitch/callback shows a Dutch page and starts EventSub on success', async () => {
  const t = await setup();
  const ok = await get(t.port, '/auth/twitch/callback?code=good&state=s');
  assert.equal(ok.status, 200);
  assert.match(String(ok.headers['content-type']), /text\/html/);
  assert.match(ok.body, /Twitch gekoppeld als wesleynederpel/);
  assert.equal(t.logins(), 1);

  const bad = await get(t.port, '/auth/twitch/callback?code=nope&state=s');
  assert.equal(bad.status, 400);
  assert.match(bad.body, /Twitch weigerde &lt;b&gt;de&lt;\/b&gt; inlogpoging\./);
  assert.ok(!bad.body.includes('<b>de</b>'));
  assert.equal(t.logins(), 1);
});

test('GET /auth/youtube redirects, or explains in Dutch when YouTube is not set up', async () => {
  const t = await setup({}, {});
  const res = await get(t.port, '/auth/youtube');
  assert.equal(res.status, 302);
  assert.equal(res.headers.location, 'https://accounts.test/auth?state=abc');
  const broken = await setup({}, {
    loginUrl: () => {
      throw new AuthError('YouTube is not configured');
    },
  });
  const res2 = await get(broken.port, '/auth/youtube');
  assert.equal(res2.status, 400);
  assert.match(res2.body, /Voer eerst npm run setup:youtube uit/);
  const absent = await setup();
  const res3 = await get(absent.port, '/auth/youtube');
  assert.equal(res3.status, 400);
  assert.match(res3.body, /npm run setup:youtube/);
});

test('GET /auth/youtube reloads youtube.bin before building the login URL', async () => {
  const order: string[] = [];
  let configured = false;
  const t = await setup({}, {
    reload: async () => {
      order.push('reload');
      configured = true;
      return 'needs_login';
    },
    loginUrl: () => {
      order.push('loginUrl');
      if (!configured) throw new AuthError('YouTube is not configured');
      return 'https://accounts.test/auth?state=new';
    },
  });
  const res = await get(t.port, '/auth/youtube');
  assert.equal(res.status, 302);
  assert.equal(res.headers.location, 'https://accounts.test/auth?state=new');
  assert.deepEqual(order, ['reload', 'loginUrl']);
});

test('GET /auth/youtube/callback shows Dutch pages, escapes the channel and notifies on success', async () => {
  const t = await setup({}, {});
  const ok = await get(t.port, '/auth/youtube/callback?code=good&state=s');
  assert.equal(ok.status, 200);
  assert.equal(ok.headers['referrer-policy'], 'no-referrer');
  assert.match(ok.body, /YouTube gekoppeld als Kanaal &lt;b&gt;X&lt;\/b&gt;/);
  assert.ok(!ok.body.includes('<b>X</b>'));
  assert.equal(t.ytLogins(), 1);

  const bad = await get(t.port, '/auth/youtube/callback?code=nope&state=s');
  assert.equal(bad.status, 400);
  assert.equal(bad.headers['referrer-policy'], 'no-referrer');
  assert.match(bad.body, /Koppelen mislukt/);
  assert.match(bad.body, /Google weigerde &lt;b&gt;de&lt;\/b&gt; poging\./);
  assert.equal(t.ytLogins(), 1);

  const absent = await setup();
  assert.equal((await get(absent.port, '/auth/youtube/callback?code=good&state=s')).status, 400);
});

test('rejects a foreign Origin with 403', async () => {
  const t = await setup();
  assert.equal((await get(t.port, '/api/status', { Origin: 'https://evil.example' })).status, 403);
  assert.equal((await get(t.port, '/api/credits', { Origin: 'https://evil.example' })).status, 403);
  assert.equal((await get(t.port, '/api/status')).status, 200);
  assert.equal((await get(t.port, '/api/status', { Origin: 'http://127.0.0.1:4790' })).status, 200);
  assert.equal((await get(t.port, '/api/status', { Origin: 'http://localhost:4790' })).status, 200);
});

test('rejects a foreign Host header (DNS rebinding) with 403', async () => {
  const t = await setup();
  assert.equal((await get(t.port, '/api/status', { Host: 'evil.example' })).status, 403);
  assert.equal((await get(t.port, '/api/status', { Host: `localhost:${t.port}` })).status, 200);
});

test('WebSocket /live counts overlay clients', async () => {
  const t = await setup();
  const ws = new WebSocket(`ws://127.0.0.1:${t.port}/live`);
  await new Promise((r) => ws.once('open', r));
  assert.equal(t.status.overlayClients, 0);
  ws.send(JSON.stringify({ type: 'hello', role: 'overlay' }));
  await waitFor(() => t.status.overlayClients === 1);
  ws.send(JSON.stringify({ type: 'hello', role: 'overlay' })); // a repeated hello counts once
  ws.close();
  await waitFor(() => t.status.overlayClients === 0);
});

test('WebSocket /live rejects a foreign Origin and ignores garbage', async () => {
  const t = await setup();
  const evil = new WebSocket(`ws://127.0.0.1:${t.port}/live`, { origin: 'https://evil.example' });
  const err = await new Promise<Error>((r) => evil.once('error', r));
  assert.match(err.message, /403/);

  const ws = new WebSocket(`ws://127.0.0.1:${t.port}/live`, { origin: 'http://localhost:4790' });
  await new Promise((r) => ws.once('open', r));
  ws.send('not json');
  ws.send(JSON.stringify({ type: 'hello', role: 'other' }));
  ws.send(JSON.stringify({ type: 'hello', role: 'overlay' }));
  await waitFor(() => t.status.overlayClients === 1);
  ws.close();
  await waitFor(() => t.status.overlayClients === 0);
});

test('GET /overlay serves overlay/index.html from webRoot; paths outside webRoot are 404', async () => {
  const t = await setup();
  const res = await get(t.port, '/overlay');
  assert.equal(res.status, 200);
  assert.match(String(res.headers['content-type']), /text\/html/);
  assert.match(res.body, /<title>Overlay<\/title>/);
  assert.equal((await get(t.port, '/../')).status, 404);
  assert.equal((await get(t.port, '/../secret.txt')).status, 404);
  assert.equal((await get(t.port, '/%2e%2e/secret.txt')).status, 404);
  assert.equal((await get(t.port, '/..%5Csecret.txt')).status, 404);
  assert.equal((await get(t.port, '/nope.js')).status, 404);
  assert.equal((await get(t.port, '/overlay/index.html')).status, 200);
});

test('non-GET on a GET-only path is 405', async () => {
  const t = await setup();
  assert.equal((await send(t.port, 'POST', '/api/status', '{}')).status, 405);
});

test('PUT /api/settings saves and GET returns it', async () => {
  const t = await setup();
  const before = JSON.parse((await get(t.port, '/api/settings')).body);
  assert.deepEqual(before, DEFAULT_SETTINGS);
  const next = { ...DEFAULT_SETTINGS, openingTitle: 'Tot de volgende keer', side: 'left' as const };
  const put = await send(t.port, 'PUT', '/api/settings', JSON.stringify(next));
  assert.equal(put.status, 200);
  assert.equal(JSON.parse(put.body).openingTitle, 'Tot de volgende keer');
  const after = JSON.parse((await get(t.port, '/api/settings')).body);
  assert.equal(after.openingTitle, 'Tot de volgende keer');
  assert.equal(after.side, 'left');
});

test('PUT /api/settings with errors returns 400 and saves nothing', async () => {
  const t = await setup();
  const bad = { ...DEFAULT_SETTINGS, accent: 'rood' };
  const put = await send(t.port, 'PUT', '/api/settings', JSON.stringify(bad));
  assert.equal(put.status, 400);
  const parsed = JSON.parse(put.body);
  assert.ok(Array.isArray(parsed.errors) && parsed.errors.length > 0);
  assert.equal(t.store.getSetting('credits'), undefined);
});

test('POST without an Origin header is 403', async () => {
  const t = await setup();
  assert.equal((await send(t.port, 'POST', '/api/sessions', undefined, {}, null)).status, 403);
  assert.equal((await send(t.port, 'PUT', '/api/settings', '{}', {}, null)).status, 403);
  assert.equal(t.store.getOpenSession(), null);
});

test('POST with a foreign Origin is 403', async () => {
  const t = await setup();
  assert.equal((await send(t.port, 'POST', '/api/sessions', undefined, {}, 'http://evil.example')).status, 403);
  assert.equal(t.store.getOpenSession(), null);
});

test('POST /api/sessions starts a manual session and closes the open one', async () => {
  const t = await setup();
  const first = t.store.openSession('stream_online', new Date('2026-11-18T20:00:00Z'));
  const res = await send(t.port, 'POST', '/api/sessions');
  assert.equal(res.status, 201);
  const { session } = JSON.parse(res.body);
  assert.equal(session.origin, 'manual');
  assert.notEqual(session.id, first);
  assert.equal(session.endedAt, null);
  assert.notEqual(t.store.getSession(first)!.endedAt, null);
  assert.equal(t.store.getOpenSession()!.id, session.id);
});

test('POST /api/sessions/:id/close closes only the open session (409 otherwise)', async () => {
  const t = await setup();
  const old = t.store.openSession('manual', new Date('2026-11-18T10:00:00Z'));
  t.store.closeSession(old, new Date('2026-11-18T11:00:00Z'));
  const open = t.store.openSession('manual', new Date('2026-11-18T20:00:00Z'));
  const testSession = t.store.openSession('manual', new Date('2026-11-18T20:30:00Z'), true);
  const closedRes = await send(t.port, 'POST', `/api/sessions/${old}/close`);
  assert.equal(closedRes.status, 409);
  assert.deepEqual(JSON.parse(closedRes.body), { error: 'Deze sessie is niet open.' });
  assert.equal((await send(t.port, 'POST', `/api/sessions/${testSession}/close`)).status, 409);
  assert.equal((await send(t.port, 'POST', '/api/sessions/9999/close')).status, 409);
  assert.equal(t.store.getOpenSession()!.id, open);
  const ok = await send(t.port, 'POST', `/api/sessions/${open}/close`);
  assert.equal(ok.status, 200);
  assert.notEqual(JSON.parse(ok.body).session.endedAt, null);
  assert.equal(t.store.getOpenSession(), null);
});

test('GET /api/sessions skips test sessions', async () => {
  const t = await setup();
  const real = t.store.openSession('manual', new Date('2026-11-18T20:00:00Z'));
  t.store.openSession('manual', new Date('2026-11-18T21:00:00Z'), true);
  const res = await get(t.port, '/api/sessions');
  assert.equal(res.status, 200);
  const { sessions } = JSON.parse(res.body);
  assert.deepEqual(
    sessions.map((s: { id: number }) => s.id),
    [real],
  );
});

test('GET /api/sessions/:id lists snapshots; GET /api/snapshots/:id returns one', async () => {
  const t = await setup();
  const sid = t.store.openSession('manual', new Date('2026-11-18T20:00:00Z'));
  const testId = t.store.openSession('manual', new Date('2026-11-18T21:00:00Z'), true);
  t.store.saveSnapshot(sid, JSON.stringify({ sessionId: sid, marker: 'een' }), new Date('2026-11-18T20:10:00Z'));
  const res = await get(t.port, `/api/sessions/${sid}`);
  assert.equal(res.status, 200);
  const body = JSON.parse(res.body);
  assert.equal(body.session.id, sid);
  assert.equal(body.snapshots.length, 1);
  assert.equal(body.snapshots[0].createdAt, '2026-11-18T20:10:00.000Z');
  const snap = await get(t.port, `/api/snapshots/${body.snapshots[0].id}`);
  assert.equal(snap.status, 200);
  assert.match(String(snap.headers['content-type']), /application\/json/);
  assert.deepEqual(JSON.parse(snap.body), { sessionId: sid, marker: 'een' });
  assert.equal((await get(t.port, '/api/sessions/9999')).status, 404);
  assert.equal((await get(t.port, `/api/sessions/${testId}`)).status, 404);
  assert.equal((await get(t.port, '/api/snapshots/9999')).status, 404);
  assert.equal((await get(t.port, '/api/sessions/abc')).status, 404);
});

test('DELETE /api/settings is 405', async () => {
  const t = await setup();
  const res = await send(t.port, 'DELETE', '/api/settings');
  assert.equal(res.status, 405);
  assert.match(String(res.headers.allow), /PUT/);
  assert.equal((await send(t.port, 'POST', '/api/sessions/1')).status, 405);
});

test('a broken body never yields 500', async () => {
  const t = await setup();
  assert.equal((await send(t.port, 'PUT', '/api/settings', '{nope')).status, 400);
  const big = JSON.stringify({ x: 'a'.repeat(20 * 1024) });
  assert.equal((await send(t.port, 'PUT', '/api/settings', big)).status, 413);
  assert.equal((await send(t.port, 'PUT', '/api/settings', '{}', { 'content-type': 'text/plain' })).status, 415);
  assert.equal((await send(t.port, 'PUT', '/api/settings', '[]')).status, 400);
});

test('GET /api/status reflects auth state changes after startup', async () => {
  const t = await setup();
  const twitch = async () => JSON.parse((await get(t.port, '/api/status')).body).twitch;
  assert.equal(await twitch(), 'connected');
  t.auth.state = 'needs_login';
  assert.equal(await twitch(), 'needs_login');
  t.auth.state = 'error';
  assert.equal(await twitch(), 'error');
  t.auth.state = 'not_configured';
  assert.equal(await twitch(), 'not_configured');
  t.auth.state = 'ok';
  assert.equal(await twitch(), 'connected');
});

function msg(id: string, text = 'hoi'): ChatMessage {
  return {
    id, platform: 'twitch', userId: 'u1', name: 'Kijker', color: '#ffffff', badges: [], mod: false,
    action: false, reply: null, parts: [{ kind: 'text', text }], streak: null,
  };
}

function collect(ws: WebSocket): unknown[] {
  const frames: unknown[] = [];
  ws.on('message', (d) => frames.push(JSON.parse(String(d))));
  return frames;
}

test('WebSocket /live streams chat history, live frames and removals to chat clients', async () => {
  const t = await setup();
  t.chat.add(msg('tw:1'));
  const ws = new WebSocket(`ws://127.0.0.1:${t.port}/live`);
  const frames = collect(ws);
  await new Promise((r) => ws.once('open', r));
  ws.send(JSON.stringify({ type: 'hello', role: 'chat' }));
  await waitFor(() => t.status.chatClients === 1);
  await waitFor(() => frames.length === 1);
  assert.deepEqual(frames[0], { type: 'chatHistory', messages: [msg('tw:1')] });
  ws.send(JSON.stringify({ type: 'hello', role: 'chat' })); // counts once
  t.chat.add(msg('tw:2'));
  await waitFor(() => frames.length === 2);
  assert.deepEqual(frames[1], { type: 'chat', message: msg('tw:2') });
  t.chat.remove({ by: 'id', id: 'tw:1' });
  await waitFor(() => frames.length === 3);
  assert.deepEqual(frames[2], { type: 'chatRemove', removal: { by: 'id', id: 'tw:1' } });
  assert.equal(t.status.chatClients, 1);
  ws.close();
  await waitFor(() => t.status.chatClients === 0);
  assert.equal(t.status.overlayClients, 0);
});

test('overlay sockets receive no chat frames and a closed chat socket is unsubscribed', async () => {
  const t = await setup();
  const ov = new WebSocket(`ws://127.0.0.1:${t.port}/live`);
  const ovFrames = collect(ov);
  await new Promise((r) => ov.once('open', r));
  ov.send(JSON.stringify({ type: 'hello', role: 'overlay' }));
  await waitFor(() => t.status.overlayClients === 1);
  const ch = new WebSocket(`ws://127.0.0.1:${t.port}/live`);
  const chFrames = collect(ch);
  await new Promise((r) => ch.once('open', r));
  ch.send(JSON.stringify({ type: 'hello', role: 'chat' }));
  await waitFor(() => chFrames.length === 1);
  t.chat.add(msg('tw:3'));
  await waitFor(() => chFrames.length === 2);
  assert.deepEqual(ovFrames, []);
  ch.close();
  await waitFor(() => t.status.chatClients === 0);
  // after close the hub has no subscriber left for that socket: adding must not throw or count
  t.chat.add(msg('tw:4'));
  assert.equal(chFrames.length, 2);
  ov.close();
  await waitFor(() => t.status.overlayClients === 0);
});

test('GET /chat and /chat/ serve chat/index.html', async () => {
  const t = await setup();
  for (const p of ['/chat', '/chat/', '/chat?size=40']) {
    const res = await get(t.port, p);
    assert.equal(res.status, 200, p);
    assert.match(res.body, /<title>Chat<\/title>/);
  }
});

test('GET /paneel and /paneel/ serve panel/index.html', async () => {
  const t = await setup();
  for (const p of ['/paneel', '/paneel/', '/paneel?x=1']) {
    const res = await get(t.port, p);
    assert.equal(res.status, 200, p);
    assert.match(res.body, /<title>Credits-paneel<\/title>/);
  }
});

test('the assets referenced by /paneel are served with the right content type', async () => {
  const t = await setup();
  const page = await get(t.port, '/paneel');
  const refs = [...page.body.matchAll(/(?:href|src)="([^"]+)"/g)].map((m) => m[1]!);
  assert.ok(refs.length >= 2, 'page references its css and js');
  const types: Record<string, RegExp> = { '.css': /^text\/css/, '.js': /^text\/javascript/ };
  for (const ref of refs) {
    const res = await get(t.port, ref);
    assert.equal(res.status, 200, ref);
    const ext = ref.slice(ref.lastIndexOf('.'));
    assert.match(String(res.headers['content-type']), types[ext]!, ref);
  }
});

test('WebSocket /live with a foreign Origin is still 403 for chat clients', async () => {
  const t = await setup();
  const evil = new WebSocket(`ws://127.0.0.1:${t.port}/live`, { origin: 'https://evil.example' });
  const err = await new Promise<Error>((r) => evil.once('error', r));
  assert.match(err.message, /403/);
  assert.equal(t.status.chatClients, 0);
});

test('GET /api/credits?test=1 returns isTest true and saves no snapshot', async () => {
  const t = await setup();
  const res = await get(t.port, '/api/credits?test=1');
  assert.equal(res.status, 200);
  const payload = JSON.parse(res.body);
  assert.equal(payload.isTest, true);
  assert.ok(payload.sections.length > 2);
  const test = t.store.getLatestTestSession()!;
  assert.equal(payload.sessionId, test.id);
  assert.deepEqual(t.store.snapshots(test.id), []);
  // A second call reuses the same test session.
  assert.equal(JSON.parse((await get(t.port, '/api/credits?test=1')).body).sessionId, test.id);
});

test('GET /api/credits?test=1 is 409 while a real session is open', async () => {
  const t = await setup();
  t.store.openSession('manual', NOW);
  const res = await get(t.port, '/api/credits?test=1');
  assert.equal(res.status, 409);
  assert.deepEqual(JSON.parse(res.body), { error: 'Er loopt een stream. Testcredits zijn uitgeschakeld.' });
  assert.equal(t.store.getLatestTestSession(), null);
});

test('GET /api/credits (no test) never uses a test session', async () => {
  const t = await setup();
  await send(t.port, 'POST', '/api/test/data', '{}');
  assert.ok(t.store.getLatestTestSession());
  const payload = JSON.parse((await get(t.port, '/api/credits')).body);
  assert.equal(payload.isTest, false);
  assert.equal(payload.sessionId, null);
});

test('POST /api/test/data makes a fresh test session', async () => {
  const t = await setup();
  const a = await send(t.port, 'POST', '/api/test/data', '{}');
  assert.equal(a.status, 201);
  const b = await send(t.port, 'POST', '/api/test/data', '{}');
  assert.notEqual(JSON.parse(a.body).sessionId, JSON.parse(b.body).sessionId);
  assert.equal(t.store.getLatestTestSession()!.id, JSON.parse(b.body).sessionId);
  assert.equal((await send(t.port, 'POST', '/api/test/data', '{}', {}, null)).status, 403);
  assert.equal((await get(t.port, '/api/test/data')).status, 405);
});

test('POST /api/preview with draft settings uses them (accent) without saving them', async () => {
  const t = await setup();
  const draft = { ...DEFAULT_SETTINGS, accent: '#112233' };
  const res = await send(t.port, 'POST', '/api/preview', JSON.stringify({ settings: draft }));
  assert.equal(res.status, 200);
  const payload = JSON.parse(res.body);
  assert.equal(payload.isTest, true);
  assert.equal(payload.style.accent, '#112233');
  assert.equal(t.store.getSetting('credits'), undefined);
  assert.deepEqual(t.store.snapshots(payload.sessionId), []);
  const saved = JSON.parse((await send(t.port, 'POST', '/api/preview', '{}')).body);
  assert.equal(saved.style.accent, DEFAULT_SETTINGS.accent);
});

test('POST /api/preview is allowed while a real session is open and saves no snapshot', async () => {
  const t = await setup();
  const open = t.store.openSession('manual', NOW);
  const res = await send(t.port, 'POST', '/api/preview', '{}');
  assert.equal(res.status, 200);
  assert.equal(JSON.parse(res.body).isTest, true);
  assert.deepEqual(t.store.snapshots(open), []);
});

test('POST /api/preview with invalid settings is 400', async () => {
  const t = await setup();
  const res = await send(t.port, 'POST', '/api/preview', JSON.stringify({ settings: { ...DEFAULT_SETTINGS, accent: 'rood' } }));
  assert.equal(res.status, 400);
  assert.ok(JSON.parse(res.body).errors.length > 0);
});

test('POST /api/test/play is 409 live while a real session is open, and sends nothing to the overlay', async () => {
  const t = await setup();
  const ov = new WebSocket(`ws://127.0.0.1:${t.port}/live`);
  const frames = collect(ov);
  await new Promise((r) => ov.on('open', r));
  ov.send(JSON.stringify({ type: 'hello', role: 'overlay' }));
  await waitFor(() => t.status.overlayClients === 1);
  t.store.openSession('manual', NOW);
  const res = await send(t.port, 'POST', '/api/test/play');
  assert.equal(res.status, 409);
  assert.deepEqual(JSON.parse(res.body), {
    ok: false,
    reason: 'live',
    message: 'Er loopt een stream. Testcredits zijn uitgeschakeld.',
  });
  await new Promise((r) => setTimeout(r, 50));
  assert.deepEqual(frames, []);
  ov.close();
});

test('POST /api/test/play: 403 without Origin, 405 for GET, noOverlay without overlays', async () => {
  const t = await setup();
  assert.equal((await send(t.port, 'POST', '/api/test/play', undefined, {}, null)).status, 403);
  const g = await get(t.port, '/api/test/play');
  assert.equal(g.status, 405);
  assert.equal(g.headers.allow, 'POST');
  const res = await send(t.port, 'POST', '/api/test/play');
  assert.equal(res.status, 409);
  const body = JSON.parse(res.body);
  assert.equal(body.reason, 'noOverlay');
  assert.equal(body.message, 'De overlay is niet verbonden. Staat de Browser Source Credits in OBS?');
});

test('an overlay socket that replies ok makes POST /api/test/play return ok', async () => {
  const t = await setup();
  const ov = new WebSocket(`ws://127.0.0.1:${t.port}/live`);
  await new Promise((r) => ov.on('open', r));
  ov.on('message', (d) => {
    const m = JSON.parse(String(d));
    if (m.type === 'play') ov.send(JSON.stringify({ type: 'playResult', id: m.id, ok: true }));
  });
  ov.send(JSON.stringify({ type: 'hello', role: 'overlay' }));
  await waitFor(() => t.status.overlayClients === 1);
  const res = await send(t.port, 'POST', '/api/test/play');
  assert.equal(res.status, 200);
  assert.deepEqual(JSON.parse(res.body), { ok: true });
  ov.close();
});

test('an overlay socket that answers notActive gives 409 with the Dutch message', async () => {
  const t = await setup();
  const ov = new WebSocket(`ws://127.0.0.1:${t.port}/live`);
  await new Promise((r) => ov.on('open', r));
  ov.on('message', (d) => {
    const m = JSON.parse(String(d));
    if (m.type === 'play') ov.send(JSON.stringify({ type: 'playResult', id: m.id, ok: false, reason: 'notActive' }));
  });
  ov.send(JSON.stringify({ type: 'hello', role: 'overlay' }));
  await waitFor(() => t.status.overlayClients === 1);
  const res = await send(t.port, 'POST', '/api/test/play');
  assert.equal(res.status, 409);
  assert.deepEqual(JSON.parse(res.body), { ok: false, reason: 'notActive', message: 'Zet eerst de scene Ending live in Program.' });
  ov.close();
});

const FOLLOWER: Follower = { userId: '3003', login: 'nieuwe', name: 'Nieuwe', followedAt: new Date('2026-11-18T20:30:00Z') };

test('GET /api/credits shows followers from deps.followers and stores them in the snapshot', async () => {
  const calls: Array<[Date, Date | null]> = [];
  const t = await setup({}, null, async (since, until) => {
    calls.push([since, until]);
    return [FOLLOWER];
  });
  const started = new Date('2026-11-18T20:00:00Z');
  t.store.openSession('stream_online', started);
  const res = await get(t.port, '/api/credits');
  assert.equal(res.status, 200);
  const payload = JSON.parse(res.body);
  const section = payload.sections.find((s: { key: string }) => s.key === 'followers');
  assert.equal(section.rows[0].name, 'Nieuwe');
  assert.equal(calls.length, 1);
  assert.equal(calls[0]![0].toISOString(), started.toISOString());
  assert.equal(calls[0]![1], null);
  const db = new DatabaseSync(t.dbPath, { readOnly: true });
  try {
    const rows = db.prepare('SELECT json FROM snapshots').all() as Array<{ json: string }>;
    assert.equal(rows.length, 1);
    assert.deepEqual(JSON.parse(rows[0]!.json), payload);
  } finally {
    db.close();
  }
});

test('GET /api/credits still answers 200 with the other sections when deps.followers rejects', async () => {
  const t = await setup({}, null, async () => {
    throw new TypeError('boom viewer-secret');
  });
  const sid = t.store.openSession('stream_online', new Date('2026-11-18T20:00:00Z'));
  t.store.incrementChat(sid, { id: '2002', login: 'kijker', name: 'Kijker' }, new Date('2026-11-18T20:05:00Z'));
  const res = await get(t.port, '/api/credits');
  assert.equal(res.status, 200);
  const payload = JSON.parse(res.body);
  assert.equal(payload.sections.find((s: { key: string }) => s.key === 'chatters').rows[0].name, 'Kijker');
  assert.equal(payload.sections.find((s: { key: string }) => s.key === 'followers'), undefined);
  assert.equal(t.lines.filter((l) => l.includes('ollowers')).length, 1);
  assert.ok(t.lines.some((l) => l.includes('TypeError')));
  assert.ok(!t.lines.some((l) => l.includes('viewer-secret')));
});

test('GET /api/credits does not call deps.followers when the followers section is off', async () => {
  let n = 0;
  const t = await setup({}, null, async () => (n++, [FOLLOWER]));
  const settings = JSON.parse((await get(t.port, '/api/settings')).body);
  for (const s of settings.sections) if (s.key === 'followers') s.enabled = false;
  assert.equal((await send(t.port, 'PUT', '/api/settings', JSON.stringify(settings))).status, 200);
  t.store.openSession('stream_online', new Date('2026-11-18T20:00:00Z'));
  const res = await get(t.port, '/api/credits');
  assert.equal(res.status, 200);
  assert.equal(n, 0);
});

test('GET /api/credits without a session never calls deps.followers', async () => {
  let n = 0;
  const t = await setup({}, null, async () => (n++, [FOLLOWER]));
  assert.equal((await get(t.port, '/api/credits')).status, 200);
  assert.equal(n, 0);
});

test('test credits and the preview use demo followers and never call deps.followers', async () => {
  let n = 0;
  const t = await setup({}, null, async () => (n++, [FOLLOWER]));
  const hasFollowers = (body: string) =>
    JSON.parse(body).sections.some((s: { key: string; rows: unknown[] }) => s.key === 'followers' && s.rows.length > 0);
  assert.ok(hasFollowers((await get(t.port, '/api/credits?test=1')).body));
  assert.ok(hasFollowers((await send(t.port, 'POST', '/api/preview', '{}')).body));
  assert.equal(n, 0);
});

test('GET /api/status reports twitchFollowers from the token scopes', async () => {
  const asked: string[] = [];
  const t = await setup({ hasScope: (s: string) => (asked.push(s), s === 'moderator:read:followers') });
  assert.equal(JSON.parse((await get(t.port, '/api/status')).body).twitchFollowers, true);
  assert.deepEqual(asked, ['moderator:read:followers']);
  const none = await setup({ hasScope: () => false });
  assert.equal(JSON.parse((await get(none.port, '/api/status')).body).twitchFollowers, false);
});

const DL_KEY = 'dl_live_SUPERSECRETKEY123';

function fakeDonolink(
  over: { saveResult?: { ok: true } | { ok: false; status: 400 | 502; error: string }; refresh?: () => Promise<void> } = {},
) {
  const calls = { saved: [] as string[], removed: 0, refreshed: 0, windows: [] as Array<string | null> };
  const link = {
    state: 'connected' as string,
    info: { name: 'Wes', keyPrefix: 'dl_live_ab', expiresAt: null, daysLeft: null, missingScopes: [] as string[] },
    key: DL_KEY,
    saveKey: async (k: string) => (calls.saved.push(k), over.saveResult ?? { ok: true as const }),
    removeKey: async () => void calls.removed++,
  };
  const refresh = async (windowStart?: Date | null) => {
    calls.refreshed++;
    calls.windows.push(windowStart ? windowStart.toISOString() : null);
    if (over.refresh) await over.refresh();
  };
  return { calls, deps: { link, refresh } as unknown as NonNullable<Parameters<typeof createApp>[0]['donolink']>, link };
}

async function enableDonations(t: Awaited<ReturnType<typeof setup>>) {
  const settings = JSON.parse((await get(t.port, '/api/settings')).body);
  for (const s of settings.sections) if (s.key === 'donations') s.enabled = true;
  assert.equal((await send(t.port, 'PUT', '/api/settings', JSON.stringify(settings))).status, 200);
}

test('POST /api/donolink/key saves the key and answers with state and info', async () => {
  const f = fakeDonolink();
  const t = await setup({}, null, undefined, f.deps);
  const res = await send(t.port, 'POST', '/api/donolink/key', JSON.stringify({ key: DL_KEY }));
  assert.equal(res.status, 200);
  assert.deepEqual(JSON.parse(res.body), { donolink: 'connected', donolinkInfo: f.link.info });
  assert.deepEqual(f.calls.saved, [DL_KEY]);
});

test('POST /api/donolink/key passes a SaveResult failure through', async () => {
  const f = fakeDonolink({ saveResult: { ok: false, status: 502, error: 'DonoLink antwoordt niet.' } });
  const t = await setup({}, null, undefined, f.deps);
  const res = await send(t.port, 'POST', '/api/donolink/key', JSON.stringify({ key: DL_KEY }));
  assert.equal(res.status, 502);
  assert.deepEqual(JSON.parse(res.body), { error: 'DonoLink antwoordt niet.' });
});

test('POST /api/donolink/key without a string key answers 400', async () => {
  const f = fakeDonolink();
  const t = await setup({}, null, undefined, f.deps);
  for (const body of [{}, { key: 5 }, [], null]) {
    const res = await send(t.port, 'POST', '/api/donolink/key', JSON.stringify(body));
    assert.equal(res.status, 400);
    assert.deepEqual(JSON.parse(res.body), { error: 'Dit lijkt geen DonoLink-sleutel.' });
  }
  assert.deepEqual(f.calls.saved, []);
});

test('POST /api/donolink/key without Origin answers 403', async () => {
  const f = fakeDonolink();
  const t = await setup({}, null, undefined, f.deps);
  const res = await send(t.port, 'POST', '/api/donolink/key', JSON.stringify({ key: DL_KEY }), {}, null);
  assert.equal(res.status, 403);
  assert.deepEqual(f.calls.saved, []);
});

test('DELETE /api/donolink/key removes the key; GET answers 405', async () => {
  const f = fakeDonolink();
  const t = await setup({}, null, undefined, f.deps);
  const res = await send(t.port, 'DELETE', '/api/donolink/key');
  assert.equal(res.status, 200);
  assert.deepEqual(JSON.parse(res.body), { donolink: 'connected', donolinkInfo: f.link.info });
  assert.equal(f.calls.removed, 1);
  const g = await get(t.port, '/api/donolink/key');
  assert.equal(g.status, 405);
  assert.equal(g.headers.allow, 'POST, DELETE');
});

test('GET /api/status reports donolink state and info, never the key', async () => {
  const f = fakeDonolink();
  const t = await setup({}, null, undefined, f.deps);
  const res = await get(t.port, '/api/status');
  const body = JSON.parse(res.body);
  assert.equal(body.donolink, 'connected');
  assert.deepEqual(body.donolinkInfo, f.link.info);
  assert.ok(!res.body.includes(DL_KEY));
});

test('GET /api/status says not_configured with null info without the dep or when not configured', async () => {
  const t = await setup();
  const body = JSON.parse((await get(t.port, '/api/status')).body);
  assert.equal(body.donolink, 'not_configured');
  assert.equal(body.donolinkInfo, null);
  const f = fakeDonolink();
  f.link.state = 'not_configured';
  const t2 = await setup({}, null, undefined, f.deps);
  assert.equal(JSON.parse((await get(t2.port, '/api/status')).body).donolinkInfo, null);
});

test('GET /api/credits starts the donations refresh together with the followers fetch', async () => {
  const events: string[] = [];
  let release: () => void = () => {};
  const gate = new Promise<void>((r) => (release = r));
  const f = fakeDonolink({
    refresh: async () => {
      events.push('refresh:start');
      await gate;
      events.push('refresh:end');
    },
  });
  const t = await setup(
    {},
    null,
    async () => {
      events.push('followers:start');
      await gate;
      events.push('followers:end');
      return [];
    },
    f.deps,
  );
  await enableDonations(t);
  t.store.openSession('stream_online', new Date('2026-11-18T20:00:00Z'));
  const pending = get(t.port, '/api/credits');
  await waitFor(() => events.includes('refresh:start') && events.includes('followers:start'));
  assert.ok(!events.some((e) => e.endsWith(':end')));
  release();
  assert.equal((await pending).status, 200);
  assert.equal(f.calls.refreshed, 1);
  assert.equal(events.filter((e) => e === 'followers:start').length, 1);
});

test('GET /api/credits refreshes donations for the window of the snapshot session, also when it just closed', async () => {
  const f = fakeDonolink();
  const t = await setup({}, null, undefined, f.deps);
  await enableDonations(t);
  const started = new Date(Date.now() - 3 * 3_600_000);
  const id = t.store.openSession('stream_online', started);
  t.store.closeSession(id, new Date(Date.now() - 10 * 60_000));
  assert.equal(t.store.getOpenSession(), null);
  assert.equal((await get(t.port, '/api/credits')).status, 200);
  assert.deepEqual(f.calls.windows, [started.toISOString()]);
});

test('GET /api/credits does not refresh donations when the section is off', async () => {
  const f = fakeDonolink();
  const t = await setup({}, null, undefined, f.deps);
  t.store.openSession('stream_online', new Date('2026-11-18T20:00:00Z'));
  assert.equal((await get(t.port, '/api/credits')).status, 200);
  assert.equal(f.calls.refreshed, 0);
});

test('GET /api/credits still answers 200 when the donations refresh rejects', async () => {
  const f = fakeDonolink({
    refresh: async () => {
      throw new TypeError('boom donor-secret');
    },
  });
  const t = await setup({}, null, undefined, f.deps);
  await enableDonations(t);
  t.store.openSession('stream_online', new Date('2026-11-18T20:00:00Z'));
  assert.equal((await get(t.port, '/api/credits')).status, 200);
  assert.equal(t.lines.filter((l) => l.includes('Refreshing DonoLink donations failed')).length, 1);
  assert.ok(t.lines.some((l) => l.includes('TypeError')));
  assert.ok(!t.lines.some((l) => l.includes('donor-secret')));
});

test('GET /api/credits?test=1 never refreshes donations', async () => {
  const f = fakeDonolink();
  const t = await setup({}, null, undefined, f.deps);
  await enableDonations(t);
  assert.equal((await get(t.port, '/api/credits?test=1')).status, 200);
  assert.equal(f.calls.refreshed, 0);
});

test('goals: GET shows them, PUT validates and stores', async () => {
  const { port } = await setup();
  const off = { enabled: false, title: '', target: 0 };
  const donation = { enabled: true, title: 'Nieuwe PC', target: 250000, current: 154500 };
  const put = (body: unknown) => send(port, 'PUT', '/api/goals', JSON.stringify(body), { origin: ORIGIN(port), 'content-type': 'application/json' });
  assert.equal((await put({ donation: { ...donation, title: '' }, subs: off })).status, 400);
  assert.equal((await put({ donation, subs: off })).status, 200);
  assert.deepEqual(JSON.parse((await get(port, '/api/goals')).body), { donation, subs: { ...off, current: null } });
});

test('a stream client gets the chat and the live numbers', async () => {
  const { port, chat } = await setup();
  const ws = new WebSocket(`ws://127.0.0.1:${port}/live`);
  const types: string[] = [];
  cleanups.push(() => ws.terminate());
  ws.on('message', (d) => types.push((JSON.parse(String(d)) as { type: string }).type));
  await new Promise((r) => ws.on('open', r));
  ws.send(JSON.stringify({ type: 'hello', role: 'stream' }));
  const until = async (n: number) => {
    for (let i = 0; i < 100 && types.length < n; i++) await new Promise((r) => setTimeout(r, 10));
  };
  await until(2);
  chat.add({ id: 'tw:1' } as ChatMessage);
  await until(3);
  assert.deepEqual(types, ['chatHistory', 'streamData', 'chat']);
  ws.close();
});
