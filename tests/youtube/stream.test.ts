import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ChatEnded, httpOpenStream, PermanentYtError, QuotaExceeded, RateLimited, Unauthorized, type YtPage } from '../../src/youtube/stream.ts';

const API = 'https://yt.test/youtube/v3';

type Reply = { status: number; body?: unknown } | 'network';

function setup(replies: Reply[]) {
  const calls: Array<{ url: URL; auth: string | null; signal: AbortSignal | null | undefined }> = [];
  const waits: number[] = [];
  const fakeFetch = (async (input: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: new URL(String(input)), auth: new Headers(init?.headers).get('authorization'), signal: init?.signal });
    const r = replies.shift();
    if (!r) throw new Error('no more replies');
    if (r === 'network') throw new TypeError('fetch failed');
    return new Response(r.body === undefined ? null : JSON.stringify(r.body), { status: r.status });
  }) as typeof fetch;
  const wait = async (ms: number, signal: AbortSignal) => {
    waits.push(ms);
    if (signal.aborted) throw signal.reason;
  };
  const open = httpOpenStream(fakeFetch, API, wait);
  return { calls, waits, open };
}

const ok = (items: unknown[], nextPageToken: string, pollingIntervalMillis = 2000, extra: Record<string, unknown> = {}) => ({
  status: 200,
  body: { items, nextPageToken, pollingIntervalMillis, ...extra },
});
const ytError = (status: number, reason: string) => ({ status, body: { error: { code: status, errors: [{ reason }] } } });

async function take(it: AsyncIterable<YtPage>, n: number): Promise<YtPage[]> {
  const out: YtPage[] = [];
  for await (const p of it) {
    out.push(p);
    if (out.length === n) break;
  }
  return out;
}

test('polls liveChatMessages.list and yields each response as a page', async () => {
  const t = setup([ok([{ id: 'a' }], 'tok-1'), ok([{ id: 'b' }], 'tok-2', 30_000)]);
  const ac = new AbortController();
  const pages = await take(t.open({ liveChatId: 'chat-1', pageToken: null, token: 'tk', signal: ac.signal }), 2);
  assert.deepEqual(pages, [
    { items: [{ id: 'a' }], nextPageToken: 'tok-1' },
    { items: [{ id: 'b' }], nextPageToken: 'tok-2' },
  ]);
  const [first, second] = t.calls;
  assert.equal(first!.url.origin + first!.url.pathname, `${API}/liveChat/messages`);
  assert.equal(first!.url.searchParams.get('liveChatId'), 'chat-1');
  assert.equal(first!.url.searchParams.get('part'), 'id,snippet,authorDetails');
  assert.equal(first!.url.searchParams.has('pageToken'), false);
  assert.equal(first!.auth, 'Bearer tk');
  assert.equal(first!.signal, ac.signal);
  assert.equal(second!.url.searchParams.get('pageToken'), 'tok-1');
  // pollingIntervalMillis 2000 is raised to the 10 s floor.
  assert.deepEqual(t.waits, [10_000]);
});

test('starts from the given page token and honours a longer polling interval', async () => {
  const t = setup([ok([], 'tok-9', 25_000), ok([], 'tok-10')]);
  const ac = new AbortController();
  await take(t.open({ liveChatId: 'c', pageToken: 'tok-8', token: 'tk', signal: ac.signal }), 2);
  assert.equal(t.calls[0]!.url.searchParams.get('pageToken'), 'tok-8');
  assert.deepEqual(t.waits, [25_000]);
});

test('missing items or token are tolerated', async () => {
  const t = setup([{ status: 200, body: {} }]);
  const pages = await take(t.open({ liveChatId: 'c', pageToken: null, token: 'tk', signal: new AbortController().signal }), 1);
  assert.deepEqual(pages, [{ items: [], nextPageToken: null }]);
});

test('daily quota reasons throw QuotaExceeded', async () => {
  for (const reason of ['quotaExceeded', 'dailyLimitExceeded']) {
    const t = setup([ytError(403, reason)]);
    await assert.rejects(
      take(t.open({ liveChatId: 'c', pageToken: null, token: 'tk', signal: new AbortController().signal }), 1),
      QuotaExceeded,
      reason,
    );
  }
});

test('short-term rate limits throw RateLimited (transient), not QuotaExceeded', async () => {
  for (const reason of ['rateLimitExceeded', 'userRateLimitExceeded']) {
    const t = setup([ytError(403, reason)]);
    await assert.rejects(
      take(t.open({ liveChatId: 'c', pageToken: null, token: 'tk', signal: new AbortController().signal }), 1),
      (e: unknown) => e instanceof RateLimited && !(e instanceof QuotaExceeded) && !(e instanceof PermanentYtError),
      reason,
    );
  }
});

test('an ended, disabled or missing chat throws ChatEnded with the reason name', async () => {
  const cases: Array<[Reply, string]> = [
    [ytError(403, 'liveChatEnded'), 'liveChatEnded'],
    [ytError(403, 'liveChatDisabled'), 'liveChatDisabled'],
    [ytError(404, 'liveChatNotFound'), 'liveChatNotFound'],
    [{ status: 404 }, 'notFound'],
    [ytError(404, 'something <weird>'), 'notFound'],
  ];
  for (const [r, reason] of cases) {
    const t = setup([r]);
    await assert.rejects(
      take(t.open({ liveChatId: 'c', pageToken: null, token: 'tk', signal: new AbortController().signal }), 1),
      (e: unknown) => e instanceof ChatEnded && e.reason === reason,
    );
  }
});

test('other 400/403 responses throw PermanentYtError', async () => {
  for (const r of [ytError(400, 'pageTokenInvalid'), ytError(403, 'forbidden'), { status: 403 }]) {
    const t = setup([r]);
    await assert.rejects(
      take(t.open({ liveChatId: 'c', pageToken: null, token: 'tk', signal: new AbortController().signal }), 1),
      PermanentYtError,
    );
  }
});

test('401 throws Unauthorized: the access token is no longer accepted', async () => {
  const t = setup([{ status: 401 }]);
  await assert.rejects(
    take(t.open({ liveChatId: 'c', pageToken: null, token: 'tk', signal: new AbortController().signal }), 1),
    Unauthorized,
  );
});

test('5xx and network failures are transient (plain errors)', async () => {
  for (const r of [{ status: 503 }, 'network'] as Reply[]) {
    const t = setup([r]);
    await assert.rejects(
      take(t.open({ liveChatId: 'c', pageToken: null, token: 'tk', signal: new AbortController().signal }), 1),
      (e: unknown) =>
        e instanceof Error && !(e instanceof QuotaExceeded) && !(e instanceof PermanentYtError) && !(e instanceof Unauthorized),
    );
  }
});

test('aborting stops the polling loop', async () => {
  const t = setup([ok([], 'tok-1'), ok([], 'tok-2')]);
  const ac = new AbortController();
  const it = t.open({ liveChatId: 'c', pageToken: null, token: 'tk', signal: ac.signal })[Symbol.asyncIterator]();
  await it.next();
  ac.abort();
  await assert.rejects(it.next());
  assert.equal(t.calls.length, 1);
});
