import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { SCHEMA_V1, Store } from '../../src/db/store.ts';
import type { Person } from '../../src/domain/types.ts';

const T0 = new Date('2026-01-01T20:00:00.000Z');
const T1 = new Date('2026-01-01T20:05:00.000Z');
const T2 = new Date('2026-01-01T20:10:00.000Z');
const anna: Person = { id: '1', login: 'anna', name: 'Anna' };

function event(sessionId: number, externalId: string, user: Person | null = anna) {
  return {
    sessionId,
    source: 'twitch' as const,
    externalId,
    type: 'sub' as const,
    user,
    amount: 1,
    currency: null,
    occurredAt: T1,
    raw: { tier: '1000' },
  };
}

test('opens a session and finds it as the open session', () => {
  const store = Store.open(':memory:');
  const id = store.openSession('stream_online', T0);
  assert.equal(store.getOpenSession()?.origin, 'stream_online');
  assert.equal(store.getOpenSession()?.id, id);
  store.closeSession(id, T1);
  assert.equal(store.getOpenSession(), null);
  assert.equal(store.getLastClosedSession()?.id, id);
  assert.deepEqual(store.getLastClosedSession()?.endedAt, T1);
  store.close();
});

test('test sessions are ignored by getOpenSession and getLastClosedSession', () => {
  const store = Store.open(':memory:');
  const testId = store.openSession('test', T0, true);
  assert.equal(store.getOpenSession(), null);
  store.closeSession(testId, T1);
  assert.equal(store.getLastClosedSession(), null);
  assert.equal(store.getSession(testId)?.isTest, true);
  store.close();
});

test('reopenSession and updateSession change the session', () => {
  const store = Store.open(':memory:');
  const id = store.openSession('implicit', T0);
  store.closeSession(id, T1);
  store.reopenSession(id);
  assert.equal(store.getOpenSession()?.id, id);
  store.updateSession(id, { startedAt: T2, origin: 'manual' });
  const s = store.getSession(id);
  assert.deepEqual(s?.startedAt, T2);
  assert.equal(s?.origin, 'manual');
  store.close();
});

test('insertEvent is idempotent per source+externalId', () => {
  const store = Store.open(':memory:');
  const id = store.openSession('stream_online', T0);
  assert.equal(store.insertEvent(event(id, 'e1')), true);
  assert.equal(store.insertEvent(event(id, 'e1')), false);
  assert.equal(store.events(id).length, 1);
  store.close();
});

test('anonymous events store user as null', () => {
  const store = Store.open(':memory:');
  const id = store.openSession('stream_online', T0);
  store.insertEvent(event(id, 'e1', null));
  const [row] = store.events(id);
  assert.equal(row?.user, null);
  assert.equal(row?.refundedCents, 0);
  store.close();
});

test('events round-trip with a user, amount and currency', () => {
  const store = Store.open(':memory:');
  const id = store.openSession('stream_online', T0);
  store.insertEvent({ ...event(id, 'd1'), source: 'donolink', type: 'donation', amount: 500, currency: 'EUR', refundedCents: 100 });
  assert.deepEqual(store.events(id)[0], {
    sessionId: id,
    source: 'donolink',
    externalId: 'd1',
    type: 'donation',
    user: anna,
    amount: 500,
    refundedCents: 100,
    gifted: false,
    currency: 'EUR',
    occurredAt: T1,
  });
  store.close();
});

test('markSeen dedups message ids', () => {
  const store = Store.open(':memory:');
  assert.equal(store.markSeen('twitch', 'm1', T0), true);
  assert.equal(store.markSeen('twitch', 'm1', T1), false);
  assert.equal(store.markSeen('donolink', 'm1', T1), true);
  store.close();
});

test('incrementChat accumulates and keeps first/last time', () => {
  const store = Store.open(':memory:');
  const id = store.openSession('stream_online', T0);
  store.incrementChat(id, anna, T0);
  store.incrementChat(id, { ...anna, name: 'ANNA' }, T1);
  store.incrementChat(id, { ...anna, name: 'AnnA' }, T2);
  const [row] = store.chatCounts(id);
  assert.equal(row?.count, 3);
  assert.deepEqual(row?.firstAt, T0);
  assert.deepEqual(row?.lastAt, T2);
  assert.equal(row?.name, 'AnnA');
  assert.equal(row?.login, 'anna');
  assert.equal(row?.userId, '1');
  store.close();
});

test('lastActivityAt returns the latest event or chat time', () => {
  const store = Store.open(':memory:');
  const id = store.openSession('stream_online', T0);
  assert.equal(store.lastActivityAt(id), null);
  store.insertEvent(event(id, 'e1'));
  assert.deepEqual(store.lastActivityAt(id), T1);
  store.incrementChat(id, anna, T2);
  assert.deepEqual(store.lastActivityAt(id), T2);
  store.close();
});

test('saveSnapshot returns an id; settings and state round-trip', () => {
  const store = Store.open(':memory:');
  const id = store.openSession('stream_online', T0);
  assert.equal(typeof store.saveSnapshot(id, '{"a":1}', T1), 'number');
  assert.equal(store.getSetting('accent'), undefined);
  store.putSetting('accent', { color: '#F2711C' });
  store.putSetting('accent', { color: '#000000' });
  assert.deepEqual(store.getSetting('accent'), { color: '#000000' });
  assert.equal(store.getState('cursor'), undefined);
  store.setState('cursor', 'abc');
  store.setState('cursor', 'def');
  assert.equal(store.getState('cursor'), 'def');
  store.close();
});

test('survives reopening the same file', () => {
  const dir = mkdtempSync(join(tmpdir(), 'credits-store-'));
  const file = join(dir, 'credits.db');
  try {
    const a = Store.open(file);
    const id = a.openSession('stream_online', T0);
    a.insertEvent(event(id, 'e1'));
    a.incrementChat(id, anna, T1);
    a.incrementChat(id, anna, T2);
    a.close();

    const b = Store.open(file);
    const open = b.getOpenSession();
    assert.equal(open?.id, id);
    assert.equal(b.events(id).length, 1);
    assert.equal(b.chatCounts(id)[0]?.count, 2);
    assert.equal(b.insertEvent(event(id, 'e1')), false);
    b.close();
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('getLastClosedSession can skip sessions of one origin', () => {
  const store = Store.open(':memory:');
  const a = store.openSession('stream_online', T0);
  store.closeSession(a, T1);
  const b = store.openSession('implicit', T1);
  store.closeSession(b, T2);
  assert.equal(store.getLastClosedSession()?.id, b);
  assert.equal(store.getLastClosedSession('implicit')?.id, a);
  store.close();
});

test('insertEvent with gifted true reads back gifted true', () => {
  const store = Store.open(':memory:');
  const id = store.openSession('stream_online', T0);
  store.insertEvent({ ...event(id, 'g1'), gifted: true });
  store.insertEvent(event(id, 'g2'));
  assert.deepEqual(store.events(id).map((e) => e.gifted), [true, false]);
  store.close();
});

test('migration v2 adds events.gifted (default 0) to an existing v1 database', () => {
  const dir = mkdtempSync(join(tmpdir(), 'sec-v1-'));
  const file = join(dir, 'v1.db');
  try {
    const old = new DatabaseSync(file);
    old.exec(SCHEMA_V1);
    old.exec('PRAGMA user_version = 1');
    old.exec("INSERT INTO sessions (id, started_at, origin) VALUES (1, '2026-01-01T20:00:00.000Z', 'manual')");
    old.exec(
      `INSERT INTO events (session_id, source, external_id, type, amount, occurred_at, raw_json)
       VALUES (1, 'twitch', 'old1', 'sub', 1, '2026-01-01T20:05:00.000Z', '{}')`,
    );
    old.close();
    const store = Store.open(file);
    assert.equal(store.events(1)[0]?.gifted, false);
    store.close();
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('listSessions returns real sessions newest first and skips test sessions', () => {
  const store = Store.open(':memory:');
  const a = store.openSession('stream_online', T0);
  const b = store.openSession('manual', T1);
  store.openSession('test', T2, true);
  const c = store.openSession('implicit', T2);
  assert.deepEqual(store.listSessions(10).map((s) => s.id), [c, b, a]);
  assert.deepEqual(store.listSessions(2).map((s) => s.id), [c, b]);
  store.close();
});

test('getLatestTestSession returns the newest is_test session', () => {
  const store = Store.open(':memory:');
  assert.equal(store.getLatestTestSession(), null);
  store.openSession('stream_online', T0);
  store.openSession('test', T0, true);
  const t2 = store.openSession('test', T1, true);
  assert.equal(store.getLatestTestSession()?.id, t2);
  assert.equal(store.getLatestTestSession()?.isTest, true);
  store.close();
});

test('snapshots lists a session\'s snapshots newest first and getSnapshot returns the json', () => {
  const store = Store.open(':memory:');
  const s = store.openSession('stream_online', T0);
  const other = store.openSession('manual', T0);
  const first = store.saveSnapshot(s, '{"n":1}', T1);
  const second = store.saveSnapshot(s, '{"n":2}', T2);
  store.saveSnapshot(other, '{"n":3}', T2);
  const list = store.snapshots(s);
  assert.deepEqual(list.map((x) => x.id), [second, first]);
  assert.deepEqual(list[0]!.createdAt, T2);
  const snap = store.getSnapshot(first);
  assert.deepEqual(snap, { id: first, sessionId: s, createdAt: T1, json: '{"n":1}' });
  assert.equal(store.getSnapshot(9999), null);
  store.close();
});

test('updateRefund changes refunded_cents of an existing event only', () => {
  const store = Store.open(':memory:');
  const id = store.openSession('stream_online', T0);
  store.insertEvent({ ...event(id, 'don_a'), source: 'donolink', type: 'donation', amount: 1000, currency: 'EUR', refundedCents: 0 });
  assert.equal(store.updateRefund('donolink', 'don_a', 400), true);
  assert.equal(store.events(id)[0]?.refundedCents, 400);
  assert.equal(store.updateRefund('donolink', 'don_missing', 400), false);
  assert.equal(store.updateRefund('donolink', 'don_a', 400), false); // unchanged value
  store.close();
});
