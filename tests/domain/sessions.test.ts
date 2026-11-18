import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Store } from '../../src/db/store.ts';
import { SessionManager } from '../../src/domain/sessions.ts';

const min = (m: number) => new Date(Date.UTC(2026, 0, 1, 20, 0, 0) + m * 60_000);
const hour = (h: number) => min(h * 60);
const anna = { id: '1', login: 'a', name: 'A' };

function setup() {
  const store = Store.open(':memory:');
  return { store, mgr: new SessionManager(store) };
}

test('online with no open session creates stream_online session with startedAt from event', () => {
  const { store, mgr } = setup();
  const id = mgr.onStreamOnline(min(0), min(1));
  const s = store.getSession(id)!;
  assert.equal(s.origin, 'stream_online');
  assert.deepEqual(s.startedAt, min(0));
  assert.equal(s.endedAt, null);
});

test('online within 15 min after offline reopens the previous session', () => {
  const { store, mgr } = setup();
  const first = mgr.onStreamOnline(min(0), min(0));
  mgr.onStreamOffline(min(60));
  assert.equal(mgr.onStreamOnline(min(74), min(74)), first);
  assert.equal(store.getSession(first)!.endedAt, null);

  mgr.onStreamOffline(min(120));
  const next = mgr.onStreamOnline(min(136), min(136));
  assert.notEqual(next, first);
  assert.notEqual(store.getSession(first)!.endedAt, null);
});

test('duplicate online while open returns the same session', () => {
  const { mgr } = setup();
  const id = mgr.onStreamOnline(min(0), min(0));
  assert.equal(mgr.onStreamOnline(min(0), min(1)), id);
});

test('chat without open session is ignored', () => {
  const { store, mgr } = setup();
  assert.equal(mgr.sessionForChat(), null);
  assert.equal(store.getOpenSession(), null);
  const id = mgr.onStreamOnline(min(0), min(0));
  assert.equal(mgr.sessionForChat(), id);
});

test('paid event without open session opens an implicit session', () => {
  const { store, mgr } = setup();
  const id = mgr.sessionForPaid(min(5));
  const s = store.getSession(id)!;
  assert.equal(s.origin, 'implicit');
  assert.deepEqual(s.startedAt, min(5));
  assert.equal(mgr.sessionForPaid(min(6)), id);
});

test('online less than 30 min after implicit start promotes it', () => {
  const { store, mgr } = setup();
  const implicit = mgr.sessionForPaid(min(0));
  assert.equal(mgr.onStreamOnline(min(29), min(29)), implicit);
  const s = store.getSession(implicit)!;
  assert.equal(s.origin, 'stream_online');
  assert.deepEqual(s.startedAt, min(0));
});

test('online 30+ min after implicit start closes it and opens a new session', () => {
  const { store, mgr } = setup();
  const implicit = mgr.sessionForPaid(min(0));
  const id = mgr.onStreamOnline(min(30), min(30));
  assert.notEqual(id, implicit);
  assert.equal(store.getSession(implicit)!.origin, 'implicit');
  assert.notEqual(store.getSession(implicit)!.endedAt, null);
  assert.equal(store.getSession(id)!.origin, 'stream_online');
});

test('stale open session (no activity for 12 h) is closed on next online', () => {
  const { store, mgr } = setup();
  const old = mgr.onStreamOnline(min(0), min(0));
  store.incrementChat(old, anna, min(30));
  const id = mgr.onStreamOnline(hour(13), hour(13));
  assert.notEqual(id, old);
  assert.deepEqual(store.getSession(old)!.endedAt, min(30));

  const quiet = mgr.onStreamOnline(hour(40), hour(40));
  assert.notEqual(quiet, id);
  assert.deepEqual(store.getSession(id)!.endedAt, hour(13));
});

test('open session with recent activity is not stale', () => {
  const { store, mgr } = setup();
  const id = mgr.onStreamOnline(min(0), min(0));
  store.incrementChat(id, anna, hour(12));
  assert.equal(mgr.onStreamOnline(min(5), hour(13)), id);
});

test('online for a stream that started > 15 min after the open session started closes it as a missed offline', () => {
  const { store, mgr } = setup();
  const old = mgr.onStreamOnline(min(0), min(0));
  // Offline was missed; chat after the stream kept the session fresh until just before the next stream.
  store.incrementChat(old, anna, hour(20));
  const id = mgr.onStreamOnline(hour(20), hour(20));
  assert.notEqual(id, old);
  assert.deepEqual(store.getSession(old)!.endedAt, hour(20));
  assert.equal(store.getSession(id)!.origin, 'stream_online');
  assert.deepEqual(store.getSession(id)!.startedAt, hour(20));
});

test('missed offline without activity closes at startedAt', () => {
  const { store, mgr } = setup();
  const old = mgr.onStreamOnline(min(0), min(0));
  const id = mgr.onStreamOnline(min(16), min(16));
  assert.notEqual(id, old);
  assert.deepEqual(store.getSession(old)!.endedAt, min(0));
});

test('online within 15 min of the open session start keeps it', () => {
  const { mgr } = setup();
  const id = mgr.onStreamOnline(min(0), min(0));
  assert.equal(mgr.onStreamOnline(min(15), min(15)), id);
});

test('closeIfOffline closes an open non-implicit session at its last activity, keeps implicit ones', () => {
  const { store, mgr } = setup();
  const id = mgr.onStreamOnline(min(0), min(0));
  store.incrementChat(id, anna, min(50));
  assert.equal(mgr.closeIfOffline(hour(2)), true);
  assert.deepEqual(store.getSession(id)!.endedAt, min(50));
  assert.equal(mgr.closeIfOffline(hour(2)), false);

  const implicit = mgr.sessionForPaid(hour(5));
  assert.equal(mgr.closeIfOffline(hour(5)), false);
  assert.equal(store.getSession(implicit)!.endedAt, null);

  mgr.onStreamOffline(hour(6));
  const quiet = mgr.onStreamOnline(hour(8), hour(8));
  assert.equal(mgr.closeIfOffline(hour(9)), true);
  assert.deepEqual(store.getSession(quiet)!.endedAt, hour(8));
});

test('closeIfOffline leaves a session alone within 10 min of going live (Helix /streams lag)', () => {
  const { store, mgr } = setup();
  const id = mgr.onStreamOnline(min(0), min(1));
  assert.equal(mgr.closeIfOffline(min(6)), false);
  assert.equal(store.getSession(id)!.endedAt, null);
  assert.equal(mgr.closeIfOffline(min(12)), true);
});

test('closeIfOffline leaves a just-reopened session alone (old startedAt, fresh stream.online)', () => {
  const { store, mgr } = setup();
  const id = mgr.onStreamOnline(min(0), min(0));
  mgr.onStreamOffline(hour(2));
  assert.equal(mgr.onStreamOnline(min(125), min(125)), id);
  assert.equal(mgr.closeIfOffline(min(130)), false);
  assert.equal(store.getSession(id)!.endedAt, null);
});

test('a closed implicit session is never reopened', () => {
  const { mgr } = setup();
  const implicit = mgr.sessionForPaid(min(0));
  mgr.onStreamOffline(min(1));
  assert.notEqual(mgr.onStreamOnline(min(5), min(5)), implicit);
});

test('offline and manual close without open session are no-ops', () => {
  const { store, mgr } = setup();
  mgr.onStreamOffline(min(0));
  mgr.closeManual(min(0));
  assert.equal(store.getOpenSession(), null);
});

test('startManual closes an open session and opens a manual one', () => {
  const { store, mgr } = setup();
  const a = mgr.onStreamOnline(min(0), min(0));
  const b = mgr.startManual(min(10));
  assert.notEqual(a, b);
  assert.deepEqual(store.getSession(a)!.endedAt, min(10));
  assert.equal(store.getSession(b)!.origin, 'manual');
  mgr.closeManual(min(20));
  assert.deepEqual(store.getSession(b)!.endedAt, min(20));
});
