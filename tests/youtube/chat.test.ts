import { test, mock, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { ChatHub } from '../../src/chat/hub.ts';
import type { ChatFrame } from '../../src/chat/types.ts';
import type { Logger } from '../../src/log.ts';
import type { AppStatus } from '../../src/status.ts';
import { AuthError } from '../../src/twitch/auth.ts';
import type { YouTubeAuth, YouTubeAuthState } from '../../src/youtube/auth.ts';
import { YouTubeChat } from '../../src/youtube/chat.ts';
import { ChatEnded, PermanentYtError, QuotaExceeded, RateLimited, Unauthorized, type OpenStream, type YtPage } from '../../src/youtube/stream.ts';

const API = 'https://yt.test/youtube/v3';
const TOKEN = 'yt-access-token';
const SECRET_TEXT = 'GEHEIME-CHATTEKST';
const SECRET_NAME = 'GeheimeKijker';

afterEach(() => mock.timers.reset());

const flush = async () => {
  for (let i = 0; i < 10; i++) await new Promise<void>((r) => setImmediate(r));
};

function textItem(id: string, text = SECRET_TEXT, name = SECRET_NAME, channelId = 'UCviewer') {
  return {
    id,
    snippet: { type: 'textMessageEvent', displayMessage: text },
    authorDetails: { channelId, displayName: name },
  };
}

interface StreamCtl {
  args: Parameters<OpenStream>[0];
  aborted: boolean;
  push(p: YtPage): void;
  end(): void;
  fail(e: unknown): void;
}

function fakeStreams() {
  const opened: StreamCtl[] = [];
  const openStream: OpenStream = (args) => {
    const queue: Array<{ page?: YtPage; end?: true; err?: unknown }> = [];
    let wake: (() => void) | null = null;
    const put = (x: { page?: YtPage; end?: true; err?: unknown }) => {
      queue.push(x);
      const w = wake;
      wake = null;
      w?.();
    };
    const ctl: StreamCtl = {
      args,
      aborted: false,
      push: (page) => put({ page }),
      end: () => put({ end: true }),
      fail: (err) => put({ err }),
    };
    args.signal.addEventListener('abort', () => {
      ctl.aborted = true;
      put({ err: new DOMException('aborted', 'AbortError') });
    });
    opened.push(ctl);
    return (async function* () {
      for (;;) {
        while (queue.length === 0) await new Promise<void>((r) => (wake = r));
        const x = queue.shift()!;
        if (x.err) throw x.err;
        if (x.end) return;
        yield x.page!;
      }
    })();
  };
  return { opened, openStream };
}

type BroadcastReply = { status: number; body?: unknown } | 'network';

function setup(opts: { authState?: YouTubeAuthState; live?: boolean; broadcasts?: BroadcastReply } = {}) {
  mock.timers.enable({ apis: ['setTimeout'] });
  const lines: string[] = [];
  const push = (m: string, meta?: Record<string, unknown>) => lines.push(`${m} ${JSON.stringify(meta ?? {})}`);
  const log: Logger = { info: push, warn: push, error: push };
  const auth = {
    state: opts.authState ?? ('ok' as YouTubeAuthState),
    invalidated: 0,
    invalidate() {
      auth.invalidated++;
    },
    async accessToken() {
      if (auth.state !== 'ok') throw new AuthError(`No valid YouTube token (state: ${auth.state})`);
      return TOKEN;
    },
  };
  const status: AppStatus = {
    twitch: 'connected',
    twitchLogin: null,
    overlayClients: 0,
    chatClients: 0,
    youtube: 'not_configured',
  };
  const hub = new ChatHub();
  const frames: ChatFrame[] = [];
  hub.subscribe((f) => frames.push(f));
  const ctl = {
    live: opts.live ?? true,
    broadcasts: (opts.broadcasts ?? { status: 200, body: { items: [{ snippet: { liveChatId: 'chat-1' } }] } }) as BroadcastReply,
    clock: new Date('2026-11-18T20:00:00Z'), // 12:00 Pacific
  };
  const calls: Array<{ url: string; auth: string | null }> = [];
  const fakeFetch = (async (input: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: String(input), auth: new Headers(init?.headers).get('authorization') });
    const reply = ctl.broadcasts;
    if (reply === 'network') throw new TypeError('fetch failed');
    return new Response(reply.body === undefined ? null : JSON.stringify(reply.body), { status: reply.status });
  }) as typeof fetch;
  const streams = fakeStreams();
  const chat = new YouTubeChat({
    auth: auth as unknown as YouTubeAuth,
    status,
    log,
    hub,
    isLive: () => ctl.live,
    fetch: fakeFetch,
    openStream: streams.openStream,
    apiUrl: API,
    now: () => ctl.clock,
  });
  const tick = async (ms: number) => {
    mock.timers.tick(ms);
    await flush();
  };
  return { chat, auth, status, hub, frames, lines, calls, ctl, opened: streams.opened, tick };
}

const page = (items: unknown[], nextPageToken: string | null): YtPage => ({ items, nextPageToken });

test('no YouTube calls while no Twitch session is open', async () => {
  const t = setup({ live: false });
  t.chat.start();
  await flush();
  await t.tick(180_000);
  assert.equal(t.calls.length, 0);
  assert.equal(t.opened.length, 0);
  assert.equal(t.status.youtube, 'idle');
  t.chat.stop();
});

test('finds the live chat id and connects', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  assert.equal(t.calls.length, 1);
  // broadcastStatus is the only filter (Google allows exactly one); broadcastType=all includes "stream now".
  assert.equal(t.calls[0]!.url, `${API}/liveBroadcasts?part=snippet&broadcastStatus=active&broadcastType=all`);
  assert.equal(t.calls[0]!.auth, `Bearer ${TOKEN}`);
  assert.equal(t.opened.length, 1);
  assert.equal(t.opened[0]!.args.liveChatId, 'chat-1');
  assert.equal(t.opened[0]!.args.pageToken, null);
  assert.equal(t.opened[0]!.args.token, TOKEN);
  assert.equal(t.status.youtube, 'connected');
  // An open stream is not looked up again on later ticks.
  await t.tick(60_000);
  assert.equal(t.calls.length, 1);
  assert.equal(t.opened.length, 1);
  t.chat.stop();
  assert.equal(t.opened[0]!.aborted, true);
});

test('no active broadcast keeps the status idle and looks again next minute', async () => {
  const t = setup({ broadcasts: { status: 200, body: { items: [] } } });
  t.chat.start();
  await flush();
  assert.equal(t.status.youtube, 'idle');
  assert.equal(t.opened.length, 0);
  await t.tick(59_000);
  assert.equal(t.calls.length, 1);
  await t.tick(1_000);
  assert.equal(t.calls.length, 2);
  t.chat.stop();
});

test('the first page of a new chat is skipped; later pages reach the hub', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  const s = t.opened[0]!;
  s.push(page([textItem('old-1'), textItem('old-2')], 'tok-1'));
  await flush();
  assert.equal(t.hub.history().length, 0);
  s.push(page([textItem('new-1', 'hallo'), { nonsense: true }], 'tok-2'));
  await flush();
  const h = t.hub.history();
  assert.equal(h.length, 1);
  assert.equal(h[0]!.id, 'yt:new-1');
  assert.equal(h[0]!.platform, 'youtube');
  t.chat.stop();
});

test('a first page without nextPageToken is still the only page skipped', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  const s = t.opened[0]!;
  s.push(page([textItem('old-1')], null));
  await flush();
  s.push(page([textItem('new-1')], 'tok-1'));
  await flush();
  assert.deepEqual(
    t.hub.history().map((m) => m.id),
    ['yt:new-1'],
  );
  t.chat.stop();
});

test('deleted messages and banned users are removed from the hub', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  const s = t.opened[0]!;
  s.push(page([], 'tok-1'));
  s.push(page([textItem('m1', 'a', 'A', 'UCa'), textItem('m2', 'b', 'B', 'UCb'), textItem('m3', 'c', 'B', 'UCb')], 'tok-2'));
  await flush();
  assert.equal(t.hub.history().length, 3);
  s.push(
    page(
      [
        { id: 'd1', snippet: { type: 'messageDeletedEvent', messageDeletedDetails: { deletedMessageId: 'm1' } } },
        { id: 'b1', snippet: { type: 'userBannedEvent', userBannedDetails: { bannedUserDetails: { channelId: 'UCb' } } } },
      ],
      'tok-3',
    ),
  );
  await flush();
  assert.deepEqual(t.hub.history(), []);
  const removals = t.frames.filter((f) => f.type === 'chatRemove');
  assert.equal(removals.length, 2);
  t.chat.stop();
});

test('a stream that ends reopens after 2 s with the last nextPageToken', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  const s = t.opened[0]!;
  s.push(page([], 'tok-1'));
  s.push(page([textItem('m1')], 'tok-2'));
  s.end();
  await flush();
  await t.tick(1_999);
  assert.equal(t.opened.length, 1);
  await t.tick(1);
  assert.equal(t.opened.length, 2);
  assert.equal(t.opened[1]!.args.pageToken, 'tok-2');
  assert.equal(t.opened[1]!.args.liveChatId, 'chat-1');
  // With a page token the first page is not old history: it is delivered.
  t.opened[1]!.push(page([textItem('m2')], 'tok-3'));
  await flush();
  assert.deepEqual(
    t.hub.history().map((m) => m.id),
    ['yt:m1', 'yt:m2'],
  );
  assert.equal(t.calls.length, 1); // no new broadcast lookup
  t.chat.stop();
});

test('network errors back off from 5 s doubling up to 60 s', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  const expected = [5_000, 10_000, 20_000, 40_000, 60_000, 60_000];
  for (const [i, delay] of expected.entries()) {
    t.opened[i]!.fail(new TypeError('fetch failed'));
    await flush();
    await t.tick(delay - 1);
    assert.equal(t.opened.length, i + 1, `no reopen before ${delay} ms`);
    await t.tick(1);
    assert.equal(t.opened.length, i + 2, `reopen after ${delay} ms`);
  }
  // A page resets the backoff.
  const last = t.opened.at(-1)!;
  last.push(page([], 'tok-1'));
  await flush();
  last.fail(new TypeError('fetch failed'));
  await flush();
  await t.tick(5_000);
  assert.equal(t.opened.length, expected.length + 2);
  t.chat.stop();
});

test('quota exceeded: one error log, status error, no calls until midnight Pacific Time', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  t.opened[0]!.fail(new QuotaExceeded());
  await flush();
  assert.equal(t.status.youtube, 'error');
  assert.equal(t.lines.filter((l) => /quota/i.test(l)).length, 1);
  await t.tick(60_000 * 30);
  assert.equal(t.calls.length, 1);
  assert.equal(t.opened.length, 1);
  assert.equal(t.status.youtube, 'error');

  // 07:30 UTC on Nov 19 is already Nov 19 in UTC and Europe, but still 23:30 on Nov 18 in Pacific Time.
  t.ctl.clock = new Date('2026-11-19T07:30:00Z');
  await t.tick(60_000);
  assert.equal(t.calls.length, 1);
  assert.equal(t.status.youtube, 'error');

  // Pacific midnight (PST, UTC-8): the quota has reset.
  t.ctl.clock = new Date('2026-11-19T08:01:00Z');
  await t.tick(60_000);
  assert.equal(t.calls.length, 2);
  assert.equal(t.opened.length, 2);
  assert.equal(t.status.youtube, 'connected');
  t.chat.stop();
});

test('quota exceeded during the broadcast lookup is handled the same way', async () => {
  const t = setup({ broadcasts: { status: 403, body: { error: { code: 403, errors: [{ reason: 'quotaExceeded' }] } } } });
  t.chat.start();
  await flush();
  assert.equal(t.status.youtube, 'error');
  await t.tick(60_000 * 5);
  assert.equal(t.calls.length, 1);
  t.chat.stop();
});

test('an ended chat goes idle, forgets the chat and connects to the next broadcast at the next tick', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  const s = t.opened[0]!;
  s.push(page([], 'tok-1'));
  await flush();
  t.ctl.broadcasts = { status: 200, body: { items: [] } };
  s.fail(new ChatEnded('liveChatEnded'));
  await flush();
  assert.equal(t.status.youtube, 'idle');
  assert.deepEqual(
    t.lines.filter((l) => /ended/i.test(l)),
    ['YouTube live chat ended {"reason":"liveChatEnded"}'],
  );
  await t.tick(30_000);
  assert.equal(t.opened.length, 1); // no reopen of the ended chat
  await t.tick(30_000);
  assert.equal(t.calls.length, 2);
  assert.equal(t.status.youtube, 'idle');

  t.ctl.broadcasts = { status: 200, body: { items: [{ snippet: { liveChatId: 'chat-2' } }] } };
  await t.tick(60_000);
  assert.equal(t.calls.length, 3);
  assert.equal(t.opened.length, 2);
  assert.equal(t.opened[1]!.args.liveChatId, 'chat-2');
  assert.equal(t.opened[1]!.args.pageToken, null);
  assert.equal(t.status.youtube, 'connected');
  t.chat.stop();
});

test('an ended chat of the same broadcast id starts fresh (history skipped again)', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  t.opened[0]!.push(page([], 'tok-1'));
  await flush();
  t.opened[0]!.fail(new ChatEnded('notFound'));
  await flush();
  await t.tick(60_000);
  assert.equal(t.opened.length, 2);
  assert.equal(t.opened[1]!.args.pageToken, null);
  t.chat.stop();
});

test('a rate limit backs off and retries the same day without an error status', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  t.opened[0]!.push(page([], 'tok-1'));
  await flush();
  t.opened[0]!.fail(new RateLimited('rateLimitExceeded'));
  await flush();
  assert.notEqual(t.status.youtube, 'error');
  await t.tick(4_999);
  assert.equal(t.opened.length, 1);
  await t.tick(1);
  assert.equal(t.opened.length, 2);
  assert.equal(t.opened[1]!.args.pageToken, 'tok-1');
  t.opened[1]!.fail(new RateLimited('rateLimitExceeded'));
  await flush();
  await t.tick(9_999);
  assert.equal(t.opened.length, 2);
  await t.tick(1);
  assert.equal(t.opened.length, 3);
  assert.equal(t.status.youtube, 'connected');
  assert.equal(t.lines.some((l) => /quota/i.test(l)), false);
  t.chat.stop();
});

test('a permanent error stops all calls, also on the next day', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  t.opened[0]!.fail(new PermanentYtError('HTTP 403 forbidden'));
  await flush();
  assert.equal(t.status.youtube, 'error');
  assert.equal(t.lines.filter((l) => l.startsWith('YouTube')).length >= 1, true);
  t.ctl.clock = new Date(2026, 10, 19, 12, 0, 0);
  await t.tick(60_000 * 5);
  assert.equal(t.calls.length, 1);
  assert.equal(t.opened.length, 1);
  t.chat.stop();
});

test('needs_login: no calls and status needs_login', async () => {
  const t = setup({ authState: 'needs_login' });
  t.chat.start();
  await flush();
  await t.tick(180_000);
  assert.equal(t.calls.length, 0);
  assert.equal(t.status.youtube, 'needs_login');
  t.chat.stop();
});

test('not configured: no calls and status not_configured', async () => {
  const t = setup({ authState: 'not_configured' });
  t.chat.start();
  await flush();
  await t.tick(180_000);
  assert.equal(t.calls.length, 0);
  assert.equal(t.status.youtube, 'not_configured');
  t.chat.stop();
});

test('logging in later starts the chat via start()', async () => {
  const t = setup({ authState: 'needs_login' });
  t.chat.start();
  await flush();
  t.auth.state = 'ok';
  t.chat.start();
  await flush();
  assert.equal(t.calls.length, 1);
  assert.equal(t.status.youtube, 'connected');
  t.chat.stop();
});

test('the Twitch session closing aborts the stream, sets idle and forgets the chat id', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  const s = t.opened[0]!;
  s.push(page([], 'tok-1'));
  await flush();
  t.ctl.live = false;
  await t.tick(60_000);
  assert.equal(s.aborted, true);
  assert.equal(t.status.youtube, 'idle');
  await t.tick(60_000 * 3);
  assert.equal(t.opened.length, 1);

  t.ctl.live = true;
  await t.tick(60_000);
  assert.equal(t.calls.length, 2);
  assert.equal(t.opened.length, 2);
  assert.equal(t.opened[1]!.args.pageToken, null); // fresh chat: history skipped again
  t.chat.stop();
});

test('no chat text or author name in any log line', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  const s = t.opened[0]!;
  s.push(page([textItem('m0')], 'tok-1'));
  s.push(page([textItem('m1'), { id: 'x', snippet: { type: 'weird', displayMessage: SECRET_TEXT } }], 'tok-2'));
  s.fail(new TypeError(`fetch failed ${SECRET_TEXT}`));
  await flush();
  await t.tick(5_000);
  t.opened[1]!.fail(new PermanentYtError(`bad ${SECRET_NAME}`));
  await flush();
  assert.ok(t.lines.length > 0);
  for (const l of t.lines) {
    assert.ok(!l.includes(SECRET_TEXT), l);
    assert.ok(!l.includes(SECRET_NAME), l);
    assert.ok(!l.includes(TOKEN), l);
  }
  t.chat.stop();
});

test('stop() cancels the minute ticks and pending reopen', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  t.opened[0]!.end();
  await flush();
  t.chat.stop();
  await t.tick(60_000 * 5);
  assert.equal(t.opened.length, 1);
  assert.equal(t.calls.length, 1);
});

test('a throwing live check never escapes: treated as not live, error name logged', async () => {
  const t = setup();
  const chat = new YouTubeChat({
    auth: t.auth as unknown as YouTubeAuth,
    status: t.status,
    log: { info() {}, warn() {}, error: (m) => t.lines.push(m) },
    hub: t.hub,
    isLive: () => {
      throw new Error('database is locked');
    },
    fetch: (async () => assert.fail('no fetch')) as typeof fetch,
    openStream: () => assert.fail('no stream'),
    apiUrl: API,
  });
  chat.start();
  await flush();
  await t.tick(60_000);
  assert.equal(t.status.youtube, 'idle');
  assert.ok(t.lines.includes('YouTube live check failed'));
  chat.stop();
});

/** Grows the backoff to 20 s with two failed reopens of the current stream. */
async function growBackoff(t: ReturnType<typeof setup>) {
  const n = t.opened.length;
  t.opened.at(-1)!.fail(new TypeError('fetch failed'));
  await flush();
  await t.tick(5_000);
  t.opened.at(-1)!.fail(new TypeError('fetch failed'));
  await flush();
  await t.tick(10_000);
  assert.equal(t.opened.length, n + 2);
}

/** Fails the current stream with a network error and asserts the reopen comes after exactly 5 s. */
async function expectFiveSecondRetry(t: ReturnType<typeof setup>) {
  const n = t.opened.length;
  t.opened.at(-1)!.fail(new TypeError('fetch failed'));
  await flush();
  await t.tick(4_999);
  assert.equal(t.opened.length, n, 'no reopen before 5 s');
  await t.tick(1);
  assert.equal(t.opened.length, n + 1, 'reopen after 5 s');
}

test('the backoff resets to 5 s after an ended chat', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  await growBackoff(t);
  t.opened.at(-1)!.fail(new ChatEnded('liveChatEnded'));
  await flush();
  const n = t.opened.length;
  await t.tick(60_000);
  assert.equal(t.opened.length, n + 1);
  await expectFiveSecondRetry(t);
  t.chat.stop();
});

test('the backoff resets to 5 s when the Twitch session closes', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  await growBackoff(t);
  t.ctl.live = false;
  await t.tick(60_000);
  assert.equal(t.status.youtube, 'idle');
  t.ctl.live = true;
  const n = t.opened.length;
  await t.tick(60_000);
  assert.equal(t.opened.length, n + 1);
  await expectFiveSecondRetry(t);
  t.chat.stop();
});

test('the backoff resets to 5 s on start()', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  await growBackoff(t);
  t.chat.start();
  await flush();
  await expectFiveSecondRetry(t);
  t.chat.stop();
});

test('a 401 on the open chat drops the token and reopens at once, without a log line or error status', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  const s = t.opened[0]!;
  s.push(page([], 'tok-1'));
  await flush();
  const logged = t.lines.length;
  s.fail(new Unauthorized());
  await flush();
  await t.tick(0);
  assert.equal(t.auth.invalidated, 1);
  assert.equal(t.opened.length, 2);
  assert.equal(t.opened[1]!.args.pageToken, 'tok-1');
  assert.equal(t.status.youtube, 'connected');
  assert.equal(t.lines.length, logged);
  t.chat.stop();
});

test('a second 401 in a row is a normal failure: one warn, status error, backoff', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  t.opened[0]!.fail(new Unauthorized());
  await flush();
  await t.tick(0);
  assert.equal(t.opened.length, 2);
  const logged = t.lines.length;
  t.opened[1]!.fail(new Unauthorized());
  await flush();
  assert.equal(t.lines.length, logged + 1);
  assert.equal(t.status.youtube, 'error');
  await t.tick(4_999);
  assert.equal(t.opened.length, 2);
  await t.tick(1);
  assert.equal(t.opened.length, 3);
  t.chat.stop();
});

test('a page after a quiet 401 makes the next 401 quiet again', async () => {
  const t = setup();
  t.chat.start();
  await flush();
  t.opened[0]!.fail(new Unauthorized());
  await flush();
  await t.tick(0);
  t.opened[1]!.push(page([], 'tok-1'));
  await flush();
  const logged = t.lines.length;
  t.opened[1]!.fail(new Unauthorized());
  await flush();
  await t.tick(0);
  assert.equal(t.opened.length, 3);
  assert.equal(t.auth.invalidated, 2);
  assert.equal(t.lines.length, logged);
  t.chat.stop();
});

test('a 401 on the broadcast lookup drops the token quietly; the next tick looks again', async () => {
  const t = setup({ broadcasts: { status: 401 } });
  t.chat.start();
  await flush();
  assert.equal(t.auth.invalidated, 1);
  assert.equal(t.lines.length, 0);
  assert.notEqual(t.status.youtube, 'error');
  t.ctl.broadcasts = { status: 200, body: { items: [{ snippet: { liveChatId: 'chat-1' } }] } };
  await t.tick(60_000);
  assert.equal(t.calls.length, 2);
  assert.equal(t.opened.length, 1);
  t.chat.stop();
});
