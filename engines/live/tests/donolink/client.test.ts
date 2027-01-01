import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DonoLinkError, getMe, listDonations, type ClientDeps } from '../../src/donolink/client.ts';

const API = 'https://dl.test/api/v1';
const KEY = 'dl_live_x';
const SINCE = new Date('2026-11-19T18:00:00.000Z');

interface Call { url: string; headers: Record<string, string>; signal?: AbortSignal | null }
type Item = Record<string, unknown>;

const json = (body: unknown, init: ResponseInit = { status: 200 }) => new Response(JSON.stringify(body), init);
const act = (id: string, over: Item = {}): Item => ({
  id,
  type: 'donation',
  platform: 'donolink',
  occurred_at: '2026-11-19T19:00:00.000Z',
  recorded_at: '2026-11-19T19:00:01.000Z',
  actor: { name: 'Piet' },
  message: 'secret words',
  value: 500,
  unit: 'cents',
  currency: 'EUR',
  refunded_amount_cents: null,
  ...over,
});
const pageOf = (data: unknown[], next: string | null = null) =>
  json({ data, pagination: { has_more: next !== null, next_cursor: next } });

function setup(handler: (call: Call, n: number) => Promise<Response> | Response, signal?: AbortSignal) {
  const calls: Call[] = [];
  const deps: ClientDeps = {
    fetch: (async (url: string, init?: RequestInit) => {
      const call: Call = { url: String(url), headers: (init?.headers ?? {}) as Record<string, string>, signal: init?.signal };
      calls.push(call);
      return handler(call, calls.length);
    }) as unknown as typeof fetch,
    apiUrl: API,
    signal,
  };
  return { deps, calls };
}

test('getMe parses the profile, normalises expires_at and sends the bearer key', async () => {
  const { deps, calls } = setup(() =>
    json({
      data: {
        id: 'u1',
        username: 'wes',
        display_name: 'Wes',
        scopes: ['activity:read', 'donations:read'],
        key: { prefix: 'dl_live_ab', expires_at: '2026-12-06 12:00:00.000Z' },
      },
    }),
  );
  const me = await getMe(deps, KEY);
  assert.equal(calls[0].url, `${API}/me`);
  assert.equal(calls[0].headers.authorization, 'Bearer dl_live_x');
  assert.deepEqual(me, {
    username: 'wes',
    displayName: 'Wes',
    scopes: ['activity:read', 'donations:read'],
    keyPrefix: 'dl_live_ab',
    expiresAt: new Date('2026-12-06T12:00:00.000Z'),
  });
});

test('getMe gives expiresAt null when the key does not expire', async () => {
  const { deps } = setup(() =>
    json({ data: { username: 'w', display_name: 'W', scopes: [], key: { prefix: 'p', expires_at: null } } }),
  );
  assert.equal((await getMe(deps, KEY)).expiresAt, null);
});

test('listDonations pages with cursor while has_more, oldest first, and drops message from raw', async () => {
  const { deps, calls } = setup((_c, n) =>
    n === 1 ? pageOf([act('a'), act('b', { actor: { name: '  ' } })], 'c2') : pageOf([act('c', { refunded_amount_cents: 200, currency: null })]),
  );
  const out = await listDonations(deps, KEY, SINCE);
  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, `${API}/activity?type=donation&order=asc&limit=100&since=2026-11-19T18:00:00.000Z`);
  assert.equal(calls[1].url, `${calls[0].url}&cursor=c2`);
  assert.ok(!calls[0].url.includes('until'));
  assert.deepEqual(out.map((d) => d.id), ['a', 'b', 'c']);
  assert.equal(out[0].name, 'Piet');
  assert.equal(out[1].name, null);
  assert.equal(out[0].cents, 500);
  assert.equal(out[0].refundedCents, 0);
  assert.equal(out[2].refundedCents, 200);
  assert.equal(out[2].currency, null);
  assert.deepEqual(out[0].occurredAt, new Date('2026-11-19T19:00:00.000Z'));
  assert.deepEqual(out[0].recordedAt, new Date('2026-11-19T19:00:01.000Z'));
  assert.ok(!('message' in out[0].raw));
  assert.equal(out[0].raw.id, 'a');
  assert.ok(!JSON.stringify(out).includes('secret words'));
});

test('listDonations stops at maxPages', async () => {
  let n = 0;
  const { deps, calls } = setup(() => pageOf([act(`i${++n}`)], `c${n}`));
  assert.equal((await listDonations(deps, KEY, SINCE, 3)).length, 3);
  assert.equal(calls.length, 3);
});

test('listDonations defaults to 20 pages', async () => {
  let n = 0;
  const { deps, calls } = setup(() => pageOf([act(`i${++n}`)], `c${n}`));
  await listDonations(deps, KEY, SINCE);
  assert.equal(calls.length, 20);
});

test('items with an invalid date, negative value, wrong type or no id are skipped', async () => {
  const { deps } = setup(() =>
    pageOf([
      act('bad1', { occurred_at: 'nope' }),
      act('bad2', { recorded_at: 'nope' }),
      act('bad3', { value: -1 }),
      act('bad4', { type: 'follow' }),
      act('bad5', { value: 1.5 }),
      null,
      { ...act('x'), id: undefined },
      act('ok'),
    ]),
  );
  assert.deepEqual((await listDonations(deps, KEY, SINCE)).map((d) => d.id), ['ok']);
});

test('the abort signal is passed to every fetch', async () => {
  const ac = new AbortController();
  const { deps, calls } = setup((_c, n) => (n === 1 ? pageOf([act('a')], 'c') : pageOf([])), ac.signal);
  await listDonations(deps, KEY, SINCE);
  assert.equal(calls.length, 2);
  assert.ok(calls.every((c) => c.signal === ac.signal));
});

const cases: Array<{ name: string; res: () => Response | Promise<Response>; kind: string; retry: number | null }> = [
  { name: '401', res: () => json({ error: { code: 'invalid_api_key' } }, { status: 401 }), kind: 'auth', retry: null },
  { name: '403 scope', res: () => json({ error: { code: 'insufficient_scope' } }, { status: 403 }), kind: 'scope', retry: null },
  { name: '403 account_unavailable', res: () => json({ error: { code: 'account_unavailable' } }, { status: 403 }), kind: 'unavailable', retry: null },
  { name: '403 unknown code', res: () => json({ error: { code: 'forbidden' } }, { status: 403 }), kind: 'auth', retry: null },
  { name: '429 retry-after', res: () => json({}, { status: 429, headers: { 'Retry-After': '7' } }), kind: 'rate_limit', retry: 7000 },
  { name: '429 unparsable', res: () => json({}, { status: 429, headers: { 'Retry-After': 'soon' } }), kind: 'rate_limit', retry: 60000 },
  { name: '503 no header', res: () => json({}, { status: 503 }), kind: 'unavailable', retry: 60000 },
  { name: '500', res: () => json({}, { status: 500 }), kind: 'http', retry: null },
  { name: 'network', res: () => Promise.reject(new TypeError(`connect failed with ${KEY}`)), kind: 'network', retry: null },
  { name: 'no data array', res: () => json({ nope: true }), kind: 'bad_response', retry: null },
  { name: 'not json', res: () => new Response('<html>', { status: 200 }), kind: 'bad_response', retry: null },
];

for (const c of cases) {
  for (const fn of ['getMe', 'listDonations'] as const) {
    if (c.name === 'no data array' && fn === 'getMe') continue;
    test(`${fn}: ${c.name} maps to ${c.kind} and the message never holds the key`, async () => {
      const { deps } = setup(() => c.res());
      const run = fn === 'getMe' ? getMe(deps, KEY) : listDonations(deps, KEY, SINCE);
      await assert.rejects(run, (e: unknown) => {
        assert.ok(e instanceof DonoLinkError);
        assert.equal(e.kind, c.kind);
        assert.equal(e.retryAfterMs, c.retry);
        assert.ok(!e.message.includes(KEY));
        return true;
      });
    });
  }
}

test('getMe without a data object is a bad_response', async () => {
  const { deps } = setup(() => json({ data: null }));
  await assert.rejects(getMe(deps, KEY), (e: unknown) => e instanceof DonoLinkError && e.kind === 'bad_response');
});

test('listDonations reads the lowercase "eur" DonoLink sends as EUR', async () => {
  const { deps } = setup(() => pageOf([act('a', { currency: 'eur' }), act('b', { currency: 'pln' })]));
  assert.deepEqual((await listDonations(deps, KEY, SINCE)).map((d) => d.currency), ['EUR', 'PLN']);
});
