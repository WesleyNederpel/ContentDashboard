import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Store } from '../../src/db/store.ts';
import { SessionManager } from '../../src/domain/sessions.ts';
import { DonoLinkError, type DonoLinkDonation } from '../../src/donolink/client.ts';
import { DonoLinkPoller, storeDonation, WATERMARK_KEY } from '../../src/donolink/poller.ts';

const API = 'https://donolink.test/api/v1';
const START = new Date('2026-11-19T20:00:00.000Z');
const KEY = 'dl_test_key_123456';
const TICK_TIMEOUT = 10_000;

function donation(over: Partial<DonoLinkDonation> = {}): DonoLinkDonation {
  return {
    id: 'act_1',
    occurredAt: new Date('2026-11-19T20:05:00Z'),
    recordedAt: new Date('2026-11-19T20:05:01Z'),
    name: 'Alice',
    cents: 500,
    refundedCents: 0,
    currency: 'EUR',
    raw: { id: 'act_1', type: 'donation' },
    ...over,
  };
}

type Item = Record<string, unknown>;
function item(id: string, recordedAt: string, over: Item = {}): Item {
  return {
    id,
    type: 'donation',
    platform: 'donolink',
    occurred_at: recordedAt,
    recorded_at: recordedAt,
    actor: { name: 'Bob' },
    message: 'secret message',
    value: 250,
    unit: 'cents',
    currency: 'EUR',
    refunded_amount_cents: null,
    ...over,
  };
}
const page = (data: Item[]) =>
  new Response(JSON.stringify({ data, pagination: { has_more: false, next_cursor: null } }), { status: 200 });

interface Call {
  url: string;
  since: string;
  signal?: AbortSignal | null;
}

class FakeTimers {
  next = 1;
  pending = new Map<number, { fn: () => void; ms: number }>();
  setTimer = ((fn: () => void, ms: number) => {
    const id = this.next++;
    this.pending.set(id, { fn, ms });
    return id;
  }) as unknown as typeof setTimeout;
  clearTimer = ((id: number) => {
    this.pending.delete(id);
  }) as unknown as typeof clearTimeout;
  /** Delays of the pending timers. */
  delays(): number[] {
    return [...this.pending.values()].map((t) => t.ms);
  }
  /** Only the scheduler's next timer is pending (no tick in flight). */
  idle(): boolean {
    return this.pending.size === 1 && !this.delays().includes(TICK_TIMEOUT);
  }
  /** Runs the pending timer with this delay, or the single pending timer. */
  fire(ms?: number): void {
    const entries = [...this.pending.entries()].filter(([, t]) => ms === undefined || t.ms === ms);
    assert.equal(entries.length, 1, `exactly one timer to fire (${ms ?? 'any'})`);
    const [id, t] = entries[0]!;
    this.pending.delete(id);
    t.fn();
  }
}

async function until(cond: () => boolean): Promise<void> {
  for (let i = 0; i < 200; i++) {
    if (cond()) return;
    await new Promise((r) => setImmediate(r));
  }
  assert.fail('condition not reached');
}

function setup(
  handler: (call: Call, n: number) => Promise<Response> | Response = () => page([]),
  opts: { store?: Store; now?: Date } = {},
) {
  const store = opts.store ?? Store.open(':memory:');
  const sessions = new SessionManager(store);
  const calls: Call[] = [];
  const warns: Array<{ msg: string; meta?: Record<string, unknown> }> = [];
  const reports: Array<'ok' | DonoLinkError> = [];
  const link = {
    key: KEY as string | null,
    report: (r: 'ok' | DonoLinkError) => void reports.push(r),
  };
  const timers = new FakeTimers();
  const fetchFn = (async (url: string, init?: RequestInit) => {
    const u = new URL(String(url));
    const call: Call = { url: String(url), since: u.searchParams.get('since') ?? '', signal: init?.signal };
    calls.push(call);
    return handler(call, calls.length);
  }) as unknown as typeof fetch;
  const poller = new DonoLinkPoller({
    store,
    sessions,
    link,
    fetch: fetchFn,
    apiUrl: API,
    log: { info() {}, error() {}, warn: (msg, meta) => void warns.push({ msg, meta }) },
    now: () => opts.now ?? START,
    setTimer: timers.setTimer,
    clearTimer: timers.clearTimer,
  });
  return { store, sessions, calls, warns, reports, link, timers, poller };
}

// storeDonation

test('storeDonation stores a new EUR donation in an implicit session with the donor', () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  const d = donation();
  assert.equal(storeDonation(store, sessions, d, START), 'stored');
  const open = store.getOpenSession()!;
  assert.equal(open.origin, 'implicit');
  assert.equal(open.startedAt.toISOString(), d.occurredAt.toISOString());
  const events = store.events(open.id);
  assert.equal(events.length, 1);
  const e = events[0]!;
  assert.equal(e.source, 'donolink');
  assert.equal(e.externalId, 'act_1');
  assert.equal(e.type, 'donation');
  assert.equal(e.amount, 500);
  assert.equal(e.refundedCents, 0);
  assert.equal(e.currency, 'EUR');
  assert.equal(e.occurredAt.toISOString(), d.occurredAt.toISOString());
  assert.deepEqual(e.user, { id: 'donolink:alice', login: 'alice', name: 'Alice' });
  // dedup went through markSeen
  assert.equal(store.markSeen('donolink', 'act_1', d.occurredAt), false);
});

test('storeDonation uses the open session and stores an anonymous donor as null', () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  const id = sessions.onStreamOnline(new Date('2026-11-19T19:00:00Z'), START);
  assert.equal(storeDonation(store, sessions, donation({ name: null }), START), 'stored');
  const events = store.events(id);
  assert.equal(events.length, 1);
  assert.equal(events[0]!.user, null);
});

test('storeDonation: same id again updates the refund or is unchanged, and never opens a session', () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  assert.equal(storeDonation(store, sessions, donation(), START), 'stored');
  const first = store.getOpenSession()!;
  sessions.onStreamOffline(new Date('2026-11-19T21:00:00Z'));
  assert.equal(store.getOpenSession(), null);

  assert.equal(storeDonation(store, sessions, donation({ refundedCents: 200 }), START), 'refund_updated');
  assert.equal(store.events(first.id)[0]!.refundedCents, 200);
  assert.equal(storeDonation(store, sessions, donation({ refundedCents: 200 }), START), 'unchanged');
  assert.equal(store.getOpenSession(), null);
  assert.equal(store.events(first.id).length, 1);
});

test('storeDonation skips non-EUR donations without marking them seen', () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  assert.equal(storeDonation(store, sessions, donation({ currency: 'USD' }), START), 'skipped_currency');
  assert.equal(storeDonation(store, sessions, donation({ currency: null }), START), 'skipped_currency');
  assert.equal(store.getOpenSession(), null);
  assert.equal(store.markSeen('donolink', 'act_1', START), true);
});

test('storeDonation: a failed insert leaves nothing seen, so the next poll stores it', () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  const real = store.insertEvent.bind(store);
  let fail = true;
  store.insertEvent = (e) => {
    if (fail) {
      fail = false;
      throw new Error('disk full');
    }
    return real(e);
  };
  assert.throws(() => storeDonation(store, sessions, donation(), START), /disk full/);
  assert.equal(store.getOpenSession(), null);
  assert.equal(storeDonation(store, sessions, donation(), START), 'stored');
  assert.equal(store.events(store.getOpenSession()!.id).length, 1);
});

test('storeDonation returns unchanged when the event row already exists', () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  store.insertEvent = () => false;
  assert.equal(storeDonation(store, sessions, donation(), START), 'unchanged');
});

test('storeDonation: a donation from before the open session (minus 30 min) is seen but not stored', () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  const id = sessions.onStreamOnline(new Date('2026-11-19T19:00:00Z'), START);
  const stale = donation({ occurredAt: new Date('2026-11-19T18:29:59Z') });
  assert.equal(storeDonation(store, sessions, stale, START), 'stored_offline');
  assert.equal(store.events(id).length, 0);
  assert.equal(store.markSeen('donolink', 'act_1', stale.occurredAt), false, 'marked seen');
  assert.equal(storeDonation(store, sessions, stale, START), 'unchanged');
  // Still inside the 30 min before the session start: counts.
  assert.equal(storeDonation(store, sessions, donation({ id: 'act_2', occurredAt: new Date('2026-11-19T18:31:00Z') }), START), 'stored');
  assert.equal(store.events(id).length, 1);
});

test('storeDonation: without a session, a donation older than 30 min is seen but opens no session', () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  const stale = donation({ occurredAt: new Date('2026-11-18T22:00:00Z') });
  assert.equal(storeDonation(store, sessions, stale, START), 'stored_offline');
  assert.equal(store.getOpenSession(), null);
  assert.equal(store.markSeen('donolink', 'act_1', stale.occurredAt), false, 'marked seen');
});

test('storeDonation: a donation a few minutes before going live still counts for that stream', () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  const now = new Date('2026-11-19T19:55:00Z');
  assert.equal(storeDonation(store, sessions, donation({ occurredAt: new Date('2026-11-19T19:50:00Z') }), now), 'stored');
  const implicit = store.getOpenSession()!;
  assert.equal(implicit.origin, 'implicit');
  const id = sessions.onStreamOnline(START, START);
  assert.equal(id, implicit.id);
  assert.equal(store.events(id).length, 1);
});

// tick

test('tick warns once per skipped non-EUR id', async () => {
  const { poller, warns, store } = setup(() => page([item('usd1', '2026-11-19T20:01:00Z', { currency: 'USD' })]));
  await poller.tick(false);
  await poller.tick(false);
  assert.deepEqual(
    warns.map((w) => w.msg),
    ['donolink: skipped non-EUR donation'],
  );
  assert.equal(store.getOpenSession(), null);
});

test('tick without a watermark starts at construction time, then saves and uses the latest recorded_at', async () => {
  const { poller, calls, store } = setup((_c, n) =>
    n === 1 ? page([item('a', '2026-11-19T20:01:00.000Z'), item('b', '2026-11-19T20:02:00.000Z')]) : page([]),
  );
  await poller.tick(false);
  assert.equal(calls.length, 1);
  assert.equal(calls[0]!.since, START.toISOString());
  assert.ok(calls[0]!.url.startsWith(`${API}/activity?`));
  assert.equal(store.getState(WATERMARK_KEY), '2026-11-19T20:02:00.000Z');
  const events = store.events(store.getOpenSession()!.id);
  assert.equal(events.length, 2);
  assert.equal(JSON.stringify(events).includes('secret message'), false);

  await poller.tick(false);
  assert.equal(calls[1]!.since, '2026-11-19T20:02:00.000Z');
  assert.equal(store.getState(WATERMARK_KEY), '2026-11-19T20:02:00.000Z');
});

test('tick keeps an existing later watermark when older items come back', async () => {
  const store = Store.open(':memory:');
  store.setState(WATERMARK_KEY, '2026-11-19T20:10:00.000Z');
  const { poller, calls } = setup(() => page([item('a', '2026-11-19T20:01:00.000Z')]), { store });
  await poller.tick(false);
  assert.equal(calls[0]!.since, '2026-11-19T20:10:00.000Z');
  assert.equal(store.getState(WATERMARK_KEY), '2026-11-19T20:10:00.000Z');
});

test('tick after a long offline gap advances the watermark and keeps the backlog out of the session', async () => {
  const store = Store.open(':memory:');
  store.setState(WATERMARK_KEY, '2026-11-18T20:00:00.000Z');
  const { poller } = setup(
    () => page([item('old', '2026-11-18T21:00:00.000Z'), item('new', '2026-11-19T19:58:00.000Z')]),
    { store },
  );
  await poller.tick(false);
  assert.equal(store.getState(WATERMARK_KEY), '2026-11-19T19:58:00.000Z');
  const open = store.getOpenSession()!;
  assert.equal(open.startedAt.toISOString(), '2026-11-19T19:58:00.000Z');
  assert.deepEqual(store.events(open.id).map((e) => e.externalId), ['new']);
  // The missed one still counts for the donation goal.
  const total = store.donatedAfter({ afterEventId: 0, afterOfflineId: 0 });
  assert.equal(total - store.events(open.id)[0]!.amount, store.donatedAfter({ afterEventId: store.donationMark().afterEventId, afterOfflineId: 0 }));
  assert.ok(store.donatedAfter({ afterEventId: store.donationMark().afterEventId, afterOfflineId: 0 }) > 0);
});

test('tick(true) with an open session also reads the session window and applies refunds', async () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  const sessionStart = new Date('2026-11-19T19:00:00.000Z');
  const id = sessions.onStreamOnline(sessionStart, START);
  const { poller, calls } = setup(
    (c) =>
      c.since === sessionStart.toISOString()
        ? page([item('old', '2026-11-19T19:30:00.000Z', { refunded_amount_cents: 100 })])
        : page([]),
    { store },
  );
  storeDonation(store, sessions, donation({ id: 'old', occurredAt: new Date('2026-11-19T19:30:00Z') }), START);
  await poller.tick(true);
  assert.deepEqual(
    calls.map((c) => c.since),
    [START.toISOString(), sessionStart.toISOString()],
  );
  assert.equal(store.events(id)[0]!.refundedCents, 100);
});

test('tick(true) without an open session, or with a test session, does not read a window', async () => {
  const { poller, calls, store } = setup();
  await poller.tick(true);
  assert.equal(calls.length, 1);
  store.openSession('test', new Date('2026-11-19T19:00:00Z'), true);
  await poller.tick(true);
  assert.equal(calls.length, 2);
});

test('tick fetches nothing without a key', async () => {
  const { poller, calls, link, reports } = setup();
  link.key = null;
  await poller.tick(true);
  assert.equal(calls.length, 0);
  assert.equal(reports.length, 0);
});

test('a second poller on the same store stores no duplicates after a restart', async () => {
  const store = Store.open(':memory:');
  const items = [item('a', '2026-11-19T20:01:00.000Z'), item('b', '2026-11-19T20:02:00.000Z')];
  const first = setup(() => page(items), { store });
  await first.poller.tick(false);
  store.setState(WATERMARK_KEY, START.toISOString()); // force a full re-read
  const second = setup(() => page(items), { store });
  await second.poller.tick(true);
  assert.equal(store.events(store.getOpenSession()!.id).length, 2);
});

test('key removed while a poll is in flight: nothing stored, watermark unchanged', async () => {
  let release!: (r: Response) => void;
  const { poller, link, store } = setup(
    () =>
      new Promise<Response>((r) => {
        release = r;
      }),
  );
  const running = poller.tick(false);
  await until(() => release !== undefined);
  link.key = null;
  release(page([item('a', '2026-11-19T20:01:00.000Z')]));
  await running;
  assert.equal(store.getOpenSession(), null);
  assert.equal(store.getState(WATERMARK_KEY), undefined);
});

test('a failure for the old key is not reported after the key was replaced', async () => {
  let release!: (r: Response) => void;
  const { poller, link, reports } = setup(
    () =>
      new Promise<Response>((r) => {
        release = r;
      }),
  );
  const running = poller.tick(false);
  await until(() => release !== undefined);
  link.key = 'dl_test_newkey_654321';
  release(new Response(JSON.stringify({ error: { code: 'invalid_api_key' } }), { status: 401 }));
  await running;
  assert.deepEqual(reports, []);
});

test('tick reports ok to the link after a successful fetch', async () => {
  const { poller, reports } = setup();
  await poller.tick(false);
  assert.deepEqual(reports, ['ok']);
});

// scheduler

test('start ticks at 0 ms, then every 15 s, and every 4th scheduled tick reads the window', async () => {
  const store = Store.open(':memory:');
  const sessionStart = new Date('2026-11-19T19:00:00.000Z');
  new SessionManager(store).onStreamOnline(sessionStart, START);
  const { poller, timers, calls } = setup(() => page([]), { store });
  poller.start();
  assert.deepEqual(timers.delays(), [0]);
  const windowTicks: number[] = [];
  for (let n = 1; n <= 8; n++) {
    const before = calls.length;
    timers.fire();
    await until(() => timers.idle());
    assert.deepEqual(timers.delays(), [15_000]);
    if (calls.slice(before).some((c) => c.since === sessionStart.toISOString())) windowTicks.push(n);
  }
  assert.deepEqual(windowTicks, [4, 8]);
  poller.stop();
  assert.equal(timers.pending.size, 0);
});

test('errors back off: Retry-After, doubling to 120 s, reset on success; first error of a streak is logged', async () => {
  const outcomes: Array<'ok' | 'rate' | 'net'> = ['rate', 'net', 'net', 'net', 'net', 'net', 'ok', 'net'];
  const { poller, timers, reports, warns } = setup((_c, n) => {
    const o = outcomes[n - 1];
    if (o === 'rate') return new Response('{}', { status: 429, headers: { 'retry-after': '7' } });
    if (o === 'net') throw new TypeError('fetch failed');
    return page([]);
  });
  poller.start();
  const delays: number[] = [];
  for (let i = 0; i < outcomes.length; i++) {
    timers.fire();
    await until(() => timers.idle());
    delays.push(timers.delays()[0]!);
  }
  assert.deepEqual(delays, [7_000, 30_000, 60_000, 120_000, 120_000, 120_000, 15_000, 15_000]);
  assert.equal(reports.length, outcomes.length);
  assert.equal((reports[0] as DonoLinkError).kind, 'rate_limit');
  assert.equal((reports[1] as DonoLinkError).kind, 'network');
  assert.equal(reports[6], 'ok');
  assert.deepEqual(
    warns.map((w) => w.msg),
    ['donolink: poll failed', 'donolink: poll failed'],
  );
  assert.equal(JSON.stringify(warns).includes(KEY), false);
  poller.stop();
});

test('network errors alone back off 15, 30, 60, 120, 120 s', async () => {
  const { poller, timers } = setup(() => {
    throw new TypeError('fetch failed');
  });
  poller.start();
  const delays: number[] = [];
  for (let i = 0; i < 5; i++) {
    timers.fire();
    await until(() => timers.idle());
    delays.push(timers.delays()[0]!);
  }
  assert.deepEqual(delays, [15_000, 30_000, 60_000, 120_000, 120_000]);
  poller.stop();
});

test('stop aborts an in-flight tick and schedules nothing more', async () => {
  let signal: AbortSignal | null | undefined;
  const { poller, timers, store } = setup(
    (c) =>
      new Promise<Response>(() => {
        signal = c.signal;
      }),
  );
  poller.start();
  timers.fire();
  await until(() => signal !== undefined);
  poller.stop();
  assert.equal(signal?.aborted, true);
  for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r));
  assert.equal(timers.pending.size, 0);
  assert.equal(store.getState(WATERMARK_KEY), undefined);
});

// refresh

test('refresh returns within the budget when fetch never settles, aborts it and warns once', async () => {
  let signal: AbortSignal | null | undefined;
  const { poller, timers, warns, reports } = setup(
    (c) =>
      new Promise<Response>(() => {
        signal = c.signal;
      }),
  );
  let done = false;
  const p = poller.refresh(null, 1500).then(() => {
    done = true;
  });
  await until(() => signal !== undefined);
  assert.deepEqual(timers.delays().sort((a, b) => a - b), [1500, TICK_TIMEOUT]);
  assert.equal(done, false);
  timers.fire(1500);
  await p;
  assert.equal(signal?.aborted, true);
  assert.deepEqual(
    warns.map((w) => w.msg),
    ['donolink: refresh budget exceeded'],
  );
  assert.equal(reports.length, 0);
});

test('refresh runs one window tick and never throws', async () => {
  const store = Store.open(':memory:');
  const sessionStart = new Date('2026-11-19T19:00:00.000Z');
  new SessionManager(store).onStreamOnline(sessionStart, START);
  const { poller, calls, timers } = setup(() => page([]), { store });
  await poller.refresh();
  assert.deepEqual(
    calls.map((c) => c.since),
    [START.toISOString(), sessionStart.toISOString()],
  );
  assert.equal(timers.pending.size, 0);

  const failing = setup(() => {
    throw new TypeError('fetch failed');
  });
  await failing.poller.refresh();
  assert.equal(failing.warns.length, 1);
});

test('refresh with a window start re-reads that window even when no session is open', async () => {
  const store = Store.open(':memory:');
  const sessions = new SessionManager(store);
  const sessionStart = new Date('2026-11-19T17:00:00.000Z');
  const id = sessions.onStreamOnline(sessionStart, sessionStart);
  storeDonation(store, sessions, donation({ id: 'old', occurredAt: new Date('2026-11-19T18:00:00Z') }), sessionStart);
  sessions.onStreamOffline(new Date('2026-11-19T19:50:00Z'));
  const { poller, calls } = setup(
    (c) =>
      c.since === sessionStart.toISOString()
        ? page([item('old', '2026-11-19T18:00:00.000Z', { refunded_amount_cents: 500 })])
        : page([]),
    { store },
  );
  await poller.refresh(sessionStart);
  assert.deepEqual(
    calls.map((c) => c.since),
    [START.toISOString(), sessionStart.toISOString()],
  );
  assert.equal(store.events(id)[0]!.refundedCents, 500);
  assert.equal(store.getOpenSession(), null);
});

test('a tick whose request stalls times out after 10 s and counts as a network error', async () => {
  let signal: AbortSignal | null | undefined;
  const { poller, timers, reports, warns, store } = setup(
    (c) =>
      new Promise<Response>(() => {
        signal = c.signal;
      }),
  );
  poller.start();
  timers.fire(0);
  await until(() => signal !== undefined);
  assert.deepEqual(timers.delays(), [TICK_TIMEOUT]);
  timers.fire(TICK_TIMEOUT);
  await until(() => timers.idle());
  assert.equal(signal?.aborted, true);
  assert.deepEqual(timers.delays(), [15_000]);
  assert.equal(reports.length, 1);
  assert.equal((reports[0] as DonoLinkError).kind, 'network');
  assert.deepEqual(
    warns.map((w) => w.msg),
    ['donolink: poll failed'],
  );
  assert.equal(store.getState(WATERMARK_KEY), undefined);
  poller.stop();
});

test('ticks never overlap: refresh waits for a running tick, and a scheduled tick during refresh is skipped', async () => {
  const held: Array<(r: Response) => void> = [];
  const { poller, timers, calls, warns } = setup(
    () =>
      new Promise<Response>((r) => {
        held.push(r);
      }),
  );
  poller.start();
  timers.fire(0);
  await until(() => held.length === 1);

  let done = false;
  const p = poller.refresh(null, 1500).then(() => {
    done = true;
  });
  for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r));
  assert.equal(calls.length, 1, 'refresh waits for the running tick');

  held[0]!(page([]));
  await until(() => held.length === 2);
  assert.equal(calls.length, 2, 'refresh runs its own tick afterwards');

  timers.fire(15_000);
  for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r));
  assert.equal(calls.length, 2, 'scheduled tick during refresh is skipped');
  assert.ok(timers.delays().includes(15_000), 'scheduler keeps going');

  assert.equal(done, false);
  held[1]!(page([]));
  await p;
  assert.equal(calls.length, 2);
  assert.deepEqual(warns, []);
  poller.stop();
});
