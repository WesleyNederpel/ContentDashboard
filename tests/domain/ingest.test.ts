import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Store } from '../../src/db/store.ts';
import { SessionManager } from '../../src/domain/sessions.ts';
import { Ingest } from '../../src/domain/ingest.ts';
import { normalize } from '../../src/twitch/normalize.ts';
import type { EventMeta, NormalizedEvent } from '../../src/domain/types.ts';

const BROADCASTER = '1001';
const now = new Date('2026-11-18T20:00:05Z');

interface Fixture {
  metadata: { message_id: string; message_timestamp: string; subscription_type: string };
  payload: { event: Record<string, unknown> };
}

function load(name: string, patch: Record<string, unknown> = {}, messageId?: string): NormalizedEvent | null {
  const url = new URL(`../fixtures/eventsub/${name}.json`, import.meta.url);
  const f = JSON.parse(readFileSync(url, 'utf8')) as Fixture;
  const meta: EventMeta = {
    messageId: messageId ?? f.metadata.message_id,
    timestamp: new Date(f.metadata.message_timestamp),
  };
  return normalize(f.metadata.subscription_type, { ...f.payload.event, ...patch }, meta, BROADCASTER);
}

function ev(name: string, messageId?: string): NormalizedEvent {
  const e = load(name, {}, messageId);
  assert.ok(e, `fixture ${name} should normalize`);
  return e;
}

function setup(path = ':memory:') {
  const store = Store.open(path);
  const sessions = new SessionManager(store);
  return { store, sessions, ingest: new Ingest(store, sessions) };
}

test('community gift counts its total once and its recipients are stored as gifted subs', () => {
  const { store, ingest } = setup();
  const gift = ev('channel.subscription.gift');
  assert.equal(ingest.handle(gift, now), 'stored');
  for (let i = 0; i < 5; i++) {
    const sub = load('channel.subscribe.gift', {}, `gifted-sub-${i}`);
    assert.ok(sub, 'gifted subs normalize to a gifted sub');
    assert.equal(ingest.handle(sub, now), 'stored');
  }
  const session = store.getOpenSession()!;
  const events = store.events(session.id);
  assert.equal(events.length, 6);
  const giftsubs = events.filter((e) => e.type === 'giftsub');
  assert.equal(giftsubs.length, 1);
  assert.equal(giftsubs[0]!.amount, 5);
  assert.equal(events.filter((e) => e.type === 'sub' && e.gifted).length, 5);
});

test('same message id twice is stored once', () => {
  const { store, ingest } = setup();
  ingest.handle({ kind: 'streamOnline', startedAt: new Date('2026-11-18T19:59:00Z') }, now);
  const chat = ev('channel.chat.message');
  assert.equal(ingest.handle(chat, now), 'stored');
  assert.equal(ingest.handle(chat, now), 'duplicate');
  const sub = ev('channel.subscribe');
  assert.equal(ingest.handle(sub, now), 'stored');
  assert.equal(ingest.handle(sub, now), 'duplicate');
  const id = store.getOpenSession()!.id;
  assert.equal(store.chatCounts(id)[0]!.count, 1);
  assert.equal(store.events(id).length, 1);
});

test('a duplicate paid event does not open an implicit session', () => {
  const { store, sessions, ingest } = setup();
  const sub = ev('channel.subscribe');
  assert.equal(ingest.handle(sub, now), 'stored');
  const first = store.getOpenSession()!;
  sessions.onStreamOffline(now);
  assert.equal(store.getOpenSession(), null);
  assert.equal(ingest.handle(sub, now), 'duplicate');
  assert.equal(store.getOpenSession(), null);
  assert.equal(store.getSession(first.id)!.endedAt !== null, true);
});

test('duplicate after restart', () => {
  const dir = mkdtempSync(join(tmpdir(), 'ingest-'));
  const path = join(dir, 'test.db');
  try {
    const a = setup(path);
    a.ingest.handle({ kind: 'streamOnline', startedAt: new Date('2026-11-18T19:59:00Z') }, now);
    const chat = ev('channel.chat.message');
    assert.equal(a.ingest.handle(chat, now), 'stored');
    a.store.close();

    const b = setup(path);
    assert.equal(b.ingest.handle(chat, now), 'duplicate');
    b.store.close();
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('offline chat is ignored, a sub before going live is kept', () => {
  const { store, ingest } = setup();
  assert.equal(ingest.handle(ev('channel.chat.message'), now), 'ignored');
  assert.equal(ingest.handle(ev('channel.subscribe'), now), 'stored');
  const session = store.getOpenSession()!;
  assert.equal(session.origin, 'implicit');
  assert.equal(store.events(session.id).length, 1);
  assert.equal(store.chatCounts(session.id).length, 0);
});

test('streamOnline/streamOffline are passed to the session manager', () => {
  const { store, ingest } = setup();
  const startedAt = new Date('2026-11-18T19:59:00Z');
  assert.equal(ingest.handle({ kind: 'streamOnline', startedAt }, now), 'stored');
  const open = store.getOpenSession()!;
  assert.equal(open.origin, 'stream_online');
  assert.deepEqual(open.startedAt, startedAt);
  const endedAt = new Date('2026-11-18T21:00:00Z');
  assert.equal(ingest.handle({ kind: 'streamOffline', endedAt }, now), 'stored');
  assert.equal(store.getOpenSession(), null);
  assert.deepEqual(store.getSession(open.id)!.endedAt, endedAt);
});

test('a re-delivered stream.online (same start) is a duplicate and never closes the promoted session', () => {
  const { store, ingest } = setup();
  assert.equal(ingest.handle(ev('channel.subscribe'), now), 'stored'); // implicit session before going live
  const startedAt = new Date(now.getTime() + 20 * 60_000);
  assert.equal(ingest.handle({ kind: 'streamOnline', startedAt }, now), 'stored');
  const open = store.getOpenSession()!;
  assert.equal(open.origin, 'stream_online');
  assert.equal(ingest.handle({ kind: 'streamOnline', startedAt }, now), 'duplicate');
  assert.equal(store.getOpenSession()!.id, open.id);
});

test('reconcile: not live closes an open session, live with none open opens one', () => {
  const { store, ingest } = setup();
  const startedAt = new Date('2026-11-18T19:00:00Z');
  assert.equal(ingest.reconcile(startedAt, now), 'opened');
  const open = store.getOpenSession()!;
  assert.equal(open.origin, 'stream_online');
  assert.deepEqual(open.startedAt, startedAt);
  assert.equal(ingest.reconcile(startedAt, now), 'unchanged');
  // The stream.online for this start arriving late changes nothing.
  assert.equal(ingest.handle({ kind: 'streamOnline', startedAt }, now), 'duplicate');
  const chat = ev('channel.chat.message');
  assert.equal(ingest.handle(chat, now), 'stored');
  // Within 10 min of going live, Helix "offline" is treated as lag.
  assert.equal(ingest.reconcile(null, now), 'unchanged');
  const later = new Date(now.getTime() + 15 * 60_000);
  assert.equal(ingest.reconcile(null, later), 'closed');
  assert.equal(store.getOpenSession(), null);
  assert.deepEqual(store.getSession(open.id)!.endedAt, chat.kind === 'chat' ? chat.at : null);
  assert.equal(ingest.reconcile(null, later), 'unchanged');
});

test('reconcile: a lagging "live" report for a stream that already ended does not reopen it', () => {
  const { store, ingest } = setup();
  const startedAt = new Date('2026-11-18T18:00:00Z');
  const endedAt = new Date('2026-11-18T19:58:00Z');
  assert.equal(ingest.handle({ kind: 'streamOnline', startedAt }, startedAt), 'stored');
  const id = store.getOpenSession()!.id;
  assert.equal(ingest.handle({ kind: 'streamOffline', endedAt }, endedAt), 'stored');
  assert.equal(ingest.reconcile(startedAt, now), 'unchanged');
  assert.equal(store.getOpenSession(), null);
  assert.deepEqual(store.getSession(id)!.endedAt, endedAt);
});
