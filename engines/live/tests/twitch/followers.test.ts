import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fetchFollowers, type FollowersDeps } from '../../src/twitch/followers.ts';
import { OPTIONAL_SCOPES } from '../../src/twitch/auth.ts';

const HELIX = 'https://helix.test/helix';
const SINCE = new Date('2026-11-19T20:00:00Z');

interface Call { url: string; headers: Record<string, string>; signal?: AbortSignal | null }
type Item = Record<string, unknown>;

const item = (id: string, at: string): Item => ({ user_id: id, user_login: `l${id}`, user_name: `N${id}`, followed_at: at });
const page = (data: Item[], cursor?: string) =>
  new Response(JSON.stringify({ data, pagination: cursor ? { cursor } : {}, total: 99 }), { status: 200 });

function setup(handler: (call: Call, n: number) => Promise<Response> | Response, over: Partial<FollowersDeps> = {}) {
  const calls: Call[] = [];
  const warns: Array<{ msg: string; meta?: Record<string, unknown> }> = [];
  const deps: FollowersDeps = {
    auth: {
      accessToken: async () => 'tok',
      clientId: 'cid',
      userId: '1001',
      hasScope: (s: string) => s === OPTIONAL_SCOPES[0],
    },
    fetch: (async (url: string, init?: RequestInit) => {
      const call: Call = { url: String(url), headers: (init?.headers ?? {}) as Record<string, string>, signal: init?.signal };
      calls.push(call);
      return handler(call, calls.length);
    }) as unknown as typeof fetch,
    log: { info() {}, error() {}, warn: (msg, meta) => void warns.push({ msg, meta }) },
    helixUrl: HELIX,
    ...over,
  };
  return { deps, calls, warns };
}

const abortRejects = (c: Call) =>
  new Promise<Response>((_res, rej) => {
    c.signal?.addEventListener('abort', () => rej(Object.assign(new Error('aborted'), { name: 'AbortError' })));
  });

test('requests broadcaster_id, first=100 and the auth headers', async () => {
  const { deps, calls } = setup(() => page([]));
  await fetchFollowers(deps, SINCE, null);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, `${HELIX}/channels/followers?broadcaster_id=1001&first=100`);
  assert.equal(calls[0].headers.authorization, 'Bearer tok');
  assert.equal(calls[0].headers['client-id'], 'cid');
});

test('pages with after while the oldest item is still inside the session, then stops', async () => {
  const { deps, calls } = setup((_c, n) =>
    n === 1
      ? page([item('1', '2026-11-19T22:00:00Z'), item('2', '2026-11-19T21:00:00Z')], 'c1')
      : page([item('3', '2026-11-19T20:30:00Z'), item('4', '2026-11-19T19:00:00Z')], 'c2'),
  );
  const out = await fetchFollowers(deps, SINCE, null);
  assert.equal(calls.length, 2);
  assert.ok(calls[1].url.endsWith('&after=c1'));
  assert.deepEqual(out.map((f) => f.userId), ['1', '2', '3']);
  assert.deepEqual(out[0], { userId: '1', login: 'l1', name: 'N1', followedAt: new Date('2026-11-19T22:00:00Z') });
});

test('a follow exactly at the session start is included; one after a closed session end is not', async () => {
  const { deps } = setup(() =>
    page([item('1', '2026-11-19T23:00:00Z'), item('2', '2026-11-19T22:00:00Z'), item('3', '2026-11-19T20:00:00Z')]),
  );
  const out = await fetchFollowers(deps, SINCE, new Date('2026-11-19T22:00:00Z'));
  assert.deepEqual(out.map((f) => f.userId), ['2', '3']);
});

test('stops after maxPages pages', async () => {
  let n = 0;
  const { deps, calls } = setup(() => {
    const items = Array.from({ length: 100 }, () => item(String(++n), '2026-11-19T22:00:00Z'));
    return page(items, `c${n}`);
  });
  const out = await fetchFollowers(deps, SINCE, null);
  assert.equal(calls.length, 10);
  assert.equal(out.length, 1000);
});

test('maxPages is injectable', async () => {
  let n = 0;
  const { deps, calls } = setup(() => page([item(String(++n), '2026-11-19T22:00:00Z')], 'c'), { maxPages: 3 });
  const out = await fetchFollowers(deps, SINCE, null);
  assert.equal(calls.length, 3);
  assert.equal(out.length, 3);
});

test('de-duplicates by userId across pages', async () => {
  const { deps } = setup((_c, n) =>
    n === 1
      ? page([item('1', '2026-11-19T22:00:00Z'), item('2', '2026-11-19T21:00:00Z')], 'c1')
      : page([item('2', '2026-11-19T21:00:00Z'), item('3', '2026-11-19T20:30:00Z')]),
  );
  const out = await fetchFollowers(deps, SINCE, null);
  assert.deepEqual(out.map((f) => f.userId), ['1', '2', '3']);
});

test('without the followers scope it returns [] and makes no request', async () => {
  const { deps, calls, warns } = setup(() => page([item('1', '2026-11-19T22:00:00Z')]));
  deps.auth = { ...deps.auth, hasScope: () => false };
  assert.deepEqual(await fetchFollowers(deps, SINCE, null), []);
  assert.equal(calls.length, 0);
  assert.equal(warns.length, 0);
});

test('the scope is checked after token recovery refreshed it', async () => {
  const { deps, calls, warns } = setup(() => page([item('1', '2026-11-19T22:00:00Z')]));
  let scoped = false;
  deps.auth = {
    ...deps.auth,
    hasScope: () => scoped,
    accessToken: async () => { scoped = true; return 'tok'; },
  };
  assert.equal((await fetchFollowers(deps, SINCE, null)).length, 1);
  assert.equal(calls.length, 1);
  assert.equal(warns.length, 0);
});

test('an accessToken that rejects after the budget ran out adds no second warning', async () => {
  const { deps, warns } = setup(() => page([]), { timeoutMs: 20 });
  deps.auth = {
    ...deps.auth,
    accessToken: () => new Promise<string>((_res, rej) => setTimeout(() => rej(new Error('late')), 60)),
  };
  assert.deepEqual(await fetchFollowers(deps, SINCE, null), []);
  await new Promise((r) => setTimeout(r, 100));
  assert.equal(warns.length, 1);
});

test('no token returns [] with one warning and no request', async () => {
  const { deps, calls, warns } = setup(() => page([]));
  deps.auth = { ...deps.auth, accessToken: async () => { throw new Error('nope'); } };
  assert.deepEqual(await fetchFollowers(deps, SINCE, null), []);
  assert.equal(calls.length, 0);
  assert.equal(warns.length, 1);
});

test('no userId returns [] with one warning and no request', async () => {
  const { deps, calls, warns } = setup(() => page([]));
  deps.auth = { ...deps.auth, userId: null };
  assert.deepEqual(await fetchFollowers(deps, SINCE, null), []);
  assert.equal(calls.length, 0);
  assert.equal(warns.length, 1);
});

test('a non-ok status returns [] and logs one warning with the status only', async () => {
  const { deps, warns } = setup(() => new Response('{"message":"viewer secret"}', { status: 401 }));
  assert.deepEqual(await fetchFollowers(deps, SINCE, null), []);
  assert.equal(warns.length, 1);
  assert.deepEqual(warns[0].meta, { status: 401 });
  assert.ok(!JSON.stringify(warns[0]).includes('secret'));
});

test('a fetch that outlasts the time budget is aborted and returns []', async () => {
  const { deps, calls, warns } = setup(abortRejects, { timeoutMs: 20 });
  const t0 = Date.now();
  assert.deepEqual(await fetchFollowers(deps, SINCE, null), []);
  assert.ok(Date.now() - t0 < 500);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].signal?.aborted, true);
  assert.equal(warns.length, 1);
});

test('the budget also covers accessToken', async () => {
  const { deps, warns } = setup(() => page([]), { timeoutMs: 20 });
  deps.auth = { ...deps.auth, accessToken: () => new Promise<string>(() => {}) };
  assert.deepEqual(await fetchFollowers(deps, SINCE, null), []);
  assert.equal(warns.length, 1);
});

test('items collected before the budget runs out are discarded', async () => {
  const { deps } = setup(
    (c, n) => (n === 1 ? page([item('1', '2026-11-19T22:00:00Z')], 'c') : abortRejects(c)),
    { timeoutMs: 30 },
  );
  assert.deepEqual(await fetchFollowers(deps, SINCE, null), []);
});

test('malformed items are skipped, the rest are kept', async () => {
  const { deps } = setup(() =>
    page([
      { user_id: '1', user_login: 'l1', user_name: 'N1' },
      item('2', 'nope'),
      { user_id: '3', user_login: 'l3', followed_at: '2026-11-19T22:00:00Z' },
      null as unknown as Item,
      item('4', '2026-11-19T21:00:00Z'),
    ]),
  );
  const out = await fetchFollowers(deps, SINCE, null);
  assert.deepEqual(out.map((f) => f.userId), ['4']);
});
