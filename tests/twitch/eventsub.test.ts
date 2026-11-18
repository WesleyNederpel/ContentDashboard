import { test, mock, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { loadConfig } from '../../src/config.ts';
import type { Logger } from '../../src/log.ts';
import type { Ingest } from '../../src/domain/ingest.ts';
import type { NormalizedEvent } from '../../src/domain/types.ts';
import type { AppStatus } from '../../src/status.ts';
import type { AuthState, TwitchAuth } from '../../src/twitch/auth.ts';
import { EventSubClient, SUBSCRIPTIONS, type SocketLike } from '../../src/twitch/eventsub.ts';

const HELIX = 'https://helix.test/helix';
const ES_URL = 'wss://es.test/ws';
const BROADCASTER = '1001';
const SECRET_TOKEN = 'access-token-ABC';

afterEach(() => mock.timers.reset());

const fixture = (name: string) =>
  JSON.parse(readFileSync(new URL(`../fixtures/eventsub/${name}.json`, import.meta.url), 'utf8'));

class FakeSocket implements SocketLike {
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  readonly url: string;
  constructor(url: string) {
    this.url = url;
  }
  close(): void {
    this.closed = true;
  }
  emit(msg: unknown): void {
    this.onmessage?.({ data: typeof msg === 'string' ? msg : JSON.stringify(msg) });
  }
  drop(): void {
    this.onclose?.();
  }
}

function welcome(sessionId: string, keepalive = 10) {
  return {
    metadata: { message_id: 'w-' + sessionId, message_type: 'session_welcome', message_timestamp: '2026-11-18T20:00:00Z' },
    payload: { session: { id: sessionId, status: 'connected', keepalive_timeout_seconds: keepalive } },
  };
}
const keepaliveMsg = {
  metadata: { message_id: 'k', message_type: 'session_keepalive', message_timestamp: '2026-11-18T20:00:00Z' },
  payload: {},
};

interface FetchCall {
  url: string;
  headers: Headers;
  body: any;
}

type StreamsReply = { status: number; body?: unknown } | 'network';

function setup(
  opts: {
    authState?: AuthState;
    fetchStatuses?: number[];
    refreshResult?: boolean;
    refreshThrows?: boolean;
    streams?: StreamsReply;
    chat?: (type: string, event: unknown) => void;
  } = {},
) {
  mock.timers.enable({ apis: ['setTimeout'] });
  const sockets: FakeSocket[] = [];
  const calls: FetchCall[] = [];
  const lines: string[] = [];
  const handled: NormalizedEvent[] = [];
  const reconciled: Array<Date | null> = [];
  const streamCalls: FetchCall[] = [];
  const statuses = [...(opts.fetchStatuses ?? [])];
  let refreshes = 0;
  const push = (m: string, meta?: Record<string, unknown>) => lines.push(`${m} ${JSON.stringify(meta ?? {})}`);
  const log: Logger = { info: push, warn: push, error: push };
  const auth = {
    state: opts.authState ?? 'ok',
    userId: BROADCASTER,
    login: 'testkanaal',
    clientId: 'client-id-123',
    async accessToken() {
      return SECRET_TOKEN;
    },
    async refresh() {
      refreshes++;
      if (opts.refreshThrows) throw new Error('boom');
      const ok = opts.refreshResult ?? true;
      if (!ok) auth.state = 'needs_login';
      return ok;
    },
  };
  const status: AppStatus = { twitch: 'connecting', twitchLogin: null, overlayClients: 0, chatClients: 0, youtube: 'not_configured' };
  const ingest = {
    handle: (e: NormalizedEvent) => void handled.push(e),
    reconcile: (live: Date | null) => {
      reconciled.push(live);
      return 'unchanged';
    },
  } as unknown as Ingest;
  const fakeFetch = (async (input: string | URL | Request, init?: RequestInit) => {
    if (String(input).startsWith(`${HELIX}/streams`)) {
      streamCalls.push({ url: String(input), headers: new Headers(init?.headers), body: null });
      const reply = opts.streams ?? { status: 200, body: { data: [] } };
      if (reply === 'network') throw new TypeError('fetch failed');
      return new Response(reply.body === undefined ? null : JSON.stringify(reply.body), { status: reply.status });
    }
    calls.push({ url: String(input), headers: new Headers(init?.headers), body: JSON.parse(String(init?.body)) });
    return new Response(null, { status: statuses.shift() ?? 202 });
  }) as typeof fetch;
  const client = new EventSubClient({
    auth: auth as unknown as TwitchAuth,
    ingest,
    chat: opts.chat,
    status,
    log,
    config: { ...loadConfig({ STREAM_CREDITS_DATA_DIR: 'x' }), helixUrl: HELIX, eventsubUrl: ES_URL },
    connect: (url) => {
      const s = new FakeSocket(url);
      sockets.push(s);
      return s;
    },
    fetch: fakeFetch,
    now: () => new Date('2026-11-18T20:00:01Z'),
  });
  return { client, sockets, calls, streamCalls, reconciled, lines, handled, status, auth, refreshes: () => refreshes };
}

const flush = async () => {
  for (let i = 0; i < 5; i++) await new Promise<void>((r) => setImmediate(r));
};

test('on session_welcome creates all 11 subscriptions', async () => {
  const t = setup();
  t.client.start();
  assert.equal(t.sockets.length, 1);
  assert.equal(t.sockets[0]!.url, ES_URL);
  assert.equal(t.status.twitch, 'connecting');
  t.sockets[0]!.emit(welcome('SESS1'));
  await flush();
  assert.equal(t.calls.length, 11);
  assert.equal(SUBSCRIPTIONS.length, 11);
  for (const [i, sub] of SUBSCRIPTIONS.entries()) {
    const c = t.calls[i]!;
    assert.equal(c.url, `${HELIX}/eventsub/subscriptions`);
    assert.equal(c.headers.get('authorization'), `Bearer ${SECRET_TOKEN}`);
    assert.equal(c.headers.get('client-id'), 'client-id-123');
    assert.deepEqual(c.body, {
      type: sub.type,
      version: '1',
      condition: sub.condition(BROADCASTER),
      transport: { method: 'websocket', session_id: 'SESS1' },
    });
  }
  assert.deepEqual(
    t.calls.map((c) => c.body.type),
    [
      'channel.chat.message',
      'channel.subscribe',
      'channel.subscription.message',
      'channel.subscription.gift',
      'channel.cheer',
      'stream.online',
      'stream.offline',
      'channel.chat.message_delete',
      'channel.chat.clear_user_messages',
      'channel.chat.clear',
      'channel.chat.notification',
    ],
  );
  assert.deepEqual(t.calls[0]!.body.condition, { broadcaster_user_id: BROADCASTER, user_id: BROADCASTER });
  assert.deepEqual(t.calls[6]!.body.condition, { broadcaster_user_id: BROADCASTER });
  assert.equal(t.status.twitch, 'connected');
  assert.equal(t.status.twitchLogin, 'testkanaal');
});

test('notification goes through normalize to ingest', async () => {
  const t = setup();
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  const msg = fixture('channel.cheer');
  t.sockets[0]!.emit(msg);
  assert.equal(t.handled.length, 1);
  const e = t.handled[0]!;
  assert.equal(e.kind, 'paid');
  if (e.kind === 'paid') {
    assert.equal(e.type, 'cheer');
    assert.equal(e.amount, 100);
    assert.equal(e.externalId, msg.metadata.message_id);
  }
});

test('unknown or malformed notification is logged once per type and never throws', async () => {
  const t = setup();
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  const bad = (type: string) => ({
    metadata: {
      message_id: 'm-' + Math.random(),
      message_type: 'notification',
      message_timestamp: '2026-11-18T20:00:00Z',
      subscription_type: type,
    },
    payload: { event: { bits: 'many', message: 'SECRET CHAT TEXT' } },
  });
  t.sockets[0]!.emit(bad('channel.cheer'));
  t.sockets[0]!.emit(bad('channel.cheer'));
  t.sockets[0]!.emit(bad('channel.unknown'));
  t.sockets[0]!.emit('not json {{{');
  t.sockets[0]!.emit({ metadata: null, payload: 5 });
  t.sockets[0]!.emit({ metadata: { message_type: 'notification' } });
  assert.equal(t.handled.length, 0);
  const ignored = t.lines.filter((l) => l.includes('ignored'));
  assert.equal(ignored.filter((l) => l.includes('channel.cheer')).length, 1);
  assert.equal(ignored.filter((l) => l.includes('channel.unknown')).length, 1);
  assert.ok(!t.lines.some((l) => l.includes('SECRET CHAT TEXT') || l.includes('many')));
});

test('no message within keepalive_timeout_seconds → reconnect and resubscribe', async () => {
  const t = setup();
  t.client.start();
  t.sockets[0]!.emit(welcome('S1', 10));
  await flush();
  assert.equal(t.calls.length, 11);
  mock.timers.tick(11_999);
  t.sockets[0]!.emit(keepaliveMsg); // resets the timer
  mock.timers.tick(11_999);
  assert.equal(t.sockets.length, 1);
  mock.timers.tick(1); // 12 s without a message
  assert.equal(t.sockets[0]!.closed, true);
  assert.equal(t.status.twitch, 'connecting');
  assert.equal(t.sockets.length, 1);
  mock.timers.tick(1000); // first backoff step
  assert.equal(t.sockets.length, 2);
  t.sockets[1]!.emit(welcome('S2', 10));
  await flush();
  assert.equal(t.calls.length, 22);
  assert.equal(t.calls[11]!.body.transport.session_id, 'S2');
  assert.equal(t.status.twitch, 'connected');
});

test('session_reconnect opens reconnect_url, closes the old socket after the new welcome, and does not resubscribe', async () => {
  const t = setup();
  t.client.start();
  t.sockets[0]!.emit(welcome('S1'));
  await flush();
  t.sockets[0]!.emit({
    metadata: { message_id: 'r', message_type: 'session_reconnect', message_timestamp: '2026-11-18T20:00:00Z' },
    payload: { session: { id: 'S1', status: 'reconnecting', reconnect_url: 'wss://es.test/ws?reconnect=1' } },
  });
  assert.equal(t.sockets.length, 2);
  assert.equal(t.sockets[1]!.url, 'wss://es.test/ws?reconnect=1');
  assert.equal(t.sockets[0]!.closed, false);
  t.sockets[1]!.emit(welcome('S1'));
  await flush();
  assert.equal(t.sockets[0]!.closed, true);
  assert.equal(t.calls.length, 11);
  assert.equal(t.status.twitch, 'connected');
  // the new socket is now the live one
  t.sockets[1]!.emit(fixture('channel.cheer'));
  assert.equal(t.handled.length, 1);
  // the old socket closing must not trigger another reconnect
  t.sockets[0]!.drop();
  mock.timers.tick(5000);
  assert.equal(t.sockets.length, 2);
});

test('socket close → reconnect with backoff 1, 2, 4 … capped at 30 s, back to 1 s after a successful welcome', async () => {
  const t = setup();
  t.client.start();
  let n = 1;
  for (const wait of [1000, 2000, 4000, 8000, 16000, 30000, 30000]) {
    t.sockets[n - 1]!.drop();
    mock.timers.tick(wait - 1);
    assert.equal(t.sockets.length, n, `no reconnect before ${wait} ms`);
    mock.timers.tick(1);
    assert.equal(t.sockets.length, n + 1, `reconnect after ${wait} ms`);
    n++;
  }
  t.sockets[n - 1]!.emit(welcome('OK'));
  await flush();
  assert.equal(t.status.twitch, 'connected');
  t.sockets[n - 1]!.drop();
  mock.timers.tick(999);
  assert.equal(t.sockets.length, n);
  mock.timers.tick(1);
  assert.equal(t.sockets.length, n + 1);
});

test('401 from Helix → auth.refresh() then retry once', async () => {
  const t = setup({ fetchStatuses: [401] });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  assert.equal(t.refreshes(), 1);
  assert.equal(t.calls.length, 12); // first sub twice, then 10 more
  assert.equal(t.status.twitch, 'connected');
});

test('second 401 → needs_login and no retry loop', async () => {
  const t = setup({ fetchStatuses: [401, 401] });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  assert.equal(t.calls.length, 2);
  assert.equal(t.refreshes(), 1);
  assert.equal(t.status.twitch, 'needs_login');
  assert.equal(t.sockets[0]!.closed, true);
  mock.timers.tick(120_000);
  await flush();
  assert.equal(t.sockets.length, 1);
  assert.equal(t.calls.length, 2);
});

test('refresh failure → status follows auth state and does not loop', async () => {
  const t = setup({ fetchStatuses: [401], refreshResult: false });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  assert.equal(t.status.twitch, 'needs_login');
  mock.timers.tick(120_000);
  assert.equal(t.sockets.length, 1);
});

test('revocation is logged with subscription type and status', async () => {
  const t = setup();
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  t.sockets[0]!.emit({
    metadata: {
      message_id: 'v',
      message_type: 'revocation',
      message_timestamp: '2026-11-18T20:00:00Z',
      subscription_type: 'channel.cheer',
    },
    payload: { subscription: { type: 'channel.cheer', status: 'authorization_revoked', condition: { broadcaster_user_id: '1001' } } },
  });
  const line = t.lines.find((l) => l.includes('revoked'));
  assert.ok(line);
  assert.ok(line.includes('channel.cheer') && line.includes('authorization_revoked'));
  assert.ok(!line.includes(SECRET_TOKEN));
});

test('not_configured or needs_login → does not connect', () => {
  for (const state of ['not_configured', 'needs_login'] as const) {
    const t = setup({ authState: state });
    t.client.start();
    assert.equal(t.sockets.length, 0);
    assert.equal(t.status.twitch, state);
    mock.timers.reset();
  }
});

test('stop closes the socket and prevents reconnects', async () => {
  const t = setup();
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  t.client.stop();
  assert.equal(t.sockets[0]!.closed, true);
  mock.timers.tick(120_000);
  assert.equal(t.sockets.length, 1);
});

test('auth state error at start still connects, status stays error until connected', async () => {
  const t = setup({ authState: 'error' });
  t.client.start();
  assert.equal(t.sockets.length, 1);
  assert.equal(t.status.twitch, 'error');
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  assert.equal(t.calls.length, 11);
  assert.equal(t.status.twitch, 'connected');
});

test('authorization_revoked or user_removed revocation → needs_login and halt', async () => {
  for (const reason of ['authorization_revoked', 'user_removed']) {
    const t = setup();
    t.client.start();
    t.sockets[0]!.emit(welcome('S'));
    await flush();
    t.sockets[0]!.emit({
      metadata: { message_id: 'v', message_type: 'revocation', message_timestamp: '2026-11-18T20:00:00Z' },
      payload: { subscription: { type: 'channel.cheer', status: reason } },
    });
    assert.equal(t.status.twitch, 'needs_login');
    assert.equal(t.sockets[0]!.closed, true);
    mock.timers.tick(120_000);
    assert.equal(t.sockets.length, 1);
    mock.timers.reset();
  }
});

test('a throwing auth.refresh() never rejects; it schedules a reconnect', async () => {
  const t = setup({ fetchStatuses: [401], refreshThrows: true });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  assert.equal(t.status.twitch, 'error');
  mock.timers.tick(1000);
  assert.equal(t.sockets.length, 2);
});

test('after subscribing, a live stream without open session is reconciled via Helix /streams', async () => {
  const t = setup({ streams: { status: 200, body: { data: [{ type: 'live', started_at: '2026-11-18T19:00:00Z' }] } } });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  assert.equal(t.streamCalls.length, 1);
  const c = t.streamCalls[0]!;
  assert.equal(c.url, `${HELIX}/streams?user_id=${BROADCASTER}`);
  assert.equal(c.headers.get('authorization'), `Bearer ${SECRET_TOKEN}`);
  assert.equal(c.headers.get('client-id'), 'client-id-123');
  assert.deepEqual(t.reconciled, [new Date('2026-11-18T19:00:00Z')]);
  assert.equal(t.status.twitch, 'connected');
});

test('not live → reconcile with null (closes a session whose offline was missed)', async () => {
  const t = setup({ streams: { status: 200, body: { data: [] } } });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  assert.deepEqual(t.reconciled, [null]);
});

test('a failed reconcile call is logged by status or error name and ignored', async () => {
  for (const streams of [{ status: 503 }, 'network', { status: 200, body: { nope: 1 } }] as StreamsReply[]) {
    const t = setup({ streams });
    t.client.start();
    t.sockets[0]!.emit(welcome('S'));
    await flush();
    assert.deepEqual(t.reconciled, []);
    assert.equal(t.status.twitch, 'connected');
    const line = t.lines.find((l) => l.includes('Stream status check failed'));
    assert.ok(line, `logged for ${JSON.stringify(streams)}`);
    if (streams === 'network') assert.ok(line.includes('TypeError'));
    else if (streams.status === 503) assert.ok(line.includes('503'));
    assert.ok(!line.includes(SECRET_TOKEN));
    mock.timers.tick(120_000);
    assert.equal(t.sockets.length, 1, 'no reconnect');
    mock.timers.reset();
  }
});

test('409 (already exists) counts as an active subscription', async () => {
  const t = setup({ fetchStatuses: [409] });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  assert.equal(t.calls.length, 11);
  assert.equal(t.status.twitch, 'connected');
});

test('a permanently rejected type (400/403/404) is logged once and the other types stay active', async () => {
  for (const code of [400, 403, 404]) {
    const t = setup({ fetchStatuses: [202, 202, 202, 202, code] }); // channel.cheer rejected
    t.client.start();
    t.sockets[0]!.emit(welcome('S'));
    await flush();
    assert.equal(t.calls.length, 11, `all types attempted for ${code}`);
    assert.equal(t.status.twitch, 'connected');
    const warned = t.lines.filter((l) => l.includes('not accepted'));
    assert.equal(warned.length, 1);
    assert.ok(warned[0]!.includes('channel.cheer') && warned[0]!.includes(String(code)));
    mock.timers.tick(11_000); // less than the keepalive watchdog (12 s)
    assert.equal(t.sockets.length, 1, 'no reconnect');
    assert.equal(t.sockets[0]!.closed, false);
    mock.timers.reset();
  }
});

test('a permanently rejected type is logged only once across reconnects', async () => {
  const t = setup({ fetchStatuses: [202, 202, 202, 202, 404, 202, 202, 202, 202, 202, 202, 202, 202, 202, 202, 404] });
  t.client.start();
  t.sockets[0]!.emit(welcome('S1'));
  await flush();
  t.sockets[0]!.drop();
  mock.timers.tick(1000);
  t.sockets[1]!.emit(welcome('S2'));
  await flush();
  assert.equal(t.calls.length, 22);
  assert.equal(t.lines.filter((l) => l.includes('not accepted')).length, 1);
  assert.equal(t.status.twitch, 'connected');
});

test('all types rejected permanently → status error and no reconnect loop', async () => {
  const t = setup({ fetchStatuses: Array(11).fill(403) });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  assert.equal(t.calls.length, 11);
  assert.equal(t.status.twitch, 'error');
  assert.deepEqual(t.reconciled, []);
  mock.timers.tick(120_000);
  await flush();
  assert.equal(t.sockets.length, 1);
  assert.equal(t.calls.length, 11);
});

test('429 or 5xx on a subscription → reconnect with backoff', async () => {
  for (const code of [429, 500, 503]) {
    const t = setup({ fetchStatuses: [202, code] });
    t.client.start();
    t.sockets[0]!.emit(welcome('S'));
    await flush();
    assert.equal(t.calls.length, 2);
    assert.equal(t.status.twitch, 'error');
    mock.timers.tick(999);
    assert.equal(t.sockets.length, 1);
    mock.timers.tick(1);
    assert.equal(t.sockets.length, 2);
    mock.timers.reset();
  }
});

test('auth error without client ID or user ID (unreadable secrets) → does not connect, no retry loop', async () => {
  for (const missing of ['clientId', 'userId'] as const) {
    const t = setup({ authState: 'error' });
    const a = t.auth as Record<string, unknown>;
    a[missing] = null;
    t.client.start();
    assert.equal(t.sockets.length, 0);
    assert.equal(t.status.twitch, 'error');
    mock.timers.tick(120_000);
    assert.equal(t.sockets.length, 0);
    // Once the secrets load, start() connects normally.
    a[missing] = missing === 'clientId' ? 'client-id-123' : BROADCASTER;
    t.auth.state = 'ok';
    t.client.start();
    assert.equal(t.sockets.length, 1);
    mock.timers.reset();
  }
});

test('a reconnect does not open a socket once the client ID is gone', async () => {
  const t = setup();
  t.client.start();
  t.sockets[0]!.drop();
  (t.auth as Record<string, unknown>).clientId = null;
  t.auth.state = 'error';
  mock.timers.tick(1000);
  assert.equal(t.sockets.length, 1);
  assert.equal(t.status.twitch, 'error');
  mock.timers.tick(120_000);
  assert.equal(t.sockets.length, 1);
});

test('the four chat-only types are subscribed with broadcaster and user condition', async () => {
  const t = setup();
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  const chatOnly = ['channel.chat.message_delete', 'channel.chat.clear_user_messages', 'channel.chat.clear', 'channel.chat.notification'];
  for (const type of chatOnly) {
    const c = t.calls.find((x) => x.body.type === type);
    assert.ok(c, type);
    assert.equal(c.body.version, '1');
    assert.deepEqual(c.body.condition, { broadcaster_user_id: BROADCASTER, user_id: BROADCASTER });
  }
});

test('chat sink receives channel.chat.message and ingest still gets it', async () => {
  const seen: Array<[string, unknown]> = [];
  const t = setup({ chat: (type, event) => void seen.push([type, event]) });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  const msg = fixture('channel.chat.message');
  t.sockets[0]!.emit(msg);
  assert.equal(seen.length, 1);
  assert.equal(seen[0]![0], 'channel.chat.message');
  assert.deepEqual(seen[0]![1], msg.payload.event);
  assert.equal(t.handled.length, 1);
});

test('chat-only types reach the sink, not ingest, and are not logged as ignored', async () => {
  const seen: string[] = [];
  const t = setup({ chat: (type) => void seen.push(type) });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  for (const name of ['channel.chat.message_delete', 'channel.chat.clear', 'channel.chat.clear_user_messages', 'channel.chat.notification.watch_streak']) {
    t.sockets[0]!.emit(fixture(name));
  }
  assert.deepEqual(seen, ['channel.chat.message_delete', 'channel.chat.clear', 'channel.chat.clear_user_messages', 'channel.chat.notification']);
  assert.equal(t.handled.length, 0);
  assert.ok(!t.lines.some((l) => l.includes('ignored')));
});

test('chat-only types without a sink are dropped silently', async () => {
  const t = setup();
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  t.sockets[0]!.emit(fixture('channel.chat.message_delete'));
  assert.equal(t.handled.length, 0);
  assert.ok(!t.lines.some((l) => l.includes('ignored')));
});

test('a throwing chat sink does not stop ingest or the connection and logs no content', async () => {
  const t = setup({
    chat: () => {
      throw new TypeError('SECRET CHAT TEXT');
    },
  });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  t.sockets[0]!.emit(fixture('channel.chat.message'));
  assert.equal(t.handled.length, 1);
  const errs = t.lines.filter((l) => l.includes('Chat handling failed'));
  assert.equal(errs.length, 1);
  assert.ok(errs[0]!.includes('channel.chat.message') && errs[0]!.includes('TypeError'));
  assert.ok(!t.lines.some((l) => l.includes('SECRET CHAT TEXT')));
  assert.equal(t.sockets[0]!.closed, false);
  assert.equal(t.status.twitch, 'connected');
});

test('403 on channel.chat.notification leaves the other 10 active', async () => {
  const statuses = Array(11).fill(202);
  statuses[10] = 403;
  const t = setup({ fetchStatuses: statuses });
  t.client.start();
  t.sockets[0]!.emit(welcome('S'));
  await flush();
  assert.equal(t.calls.length, 11);
  assert.equal(t.calls[10]!.body.type, 'channel.chat.notification');
  assert.equal(t.status.twitch, 'connected');
  assert.equal(t.lines.filter((l) => l.includes('not accepted')).length, 1);
});
