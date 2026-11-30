import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { normalize } from '../../src/twitch/normalize.ts';
import type { EventMeta } from '../../src/domain/types.ts';

const BROADCASTER = '1001';
const VIEWER = { id: '2002', login: 'testkijker', name: 'TestKijker' };

interface Fixture {
  metadata: { message_id: string; message_timestamp: string; subscription_type: string };
  payload: { event: Record<string, unknown> };
}

function load(name: string): { type: string; event: Record<string, unknown>; meta: EventMeta } {
  const url = new URL(`../fixtures/eventsub/${name}.json`, import.meta.url);
  const f = JSON.parse(readFileSync(url, 'utf8')) as Fixture;
  return {
    type: f.metadata.subscription_type,
    event: f.payload.event,
    meta: { messageId: f.metadata.message_id, timestamp: new Date(f.metadata.message_timestamp) },
  };
}

function run(name: string, patch: Record<string, unknown> = {}) {
  const f = load(name);
  return { f, result: normalize(f.type, { ...f.event, ...patch }, f.meta, BROADCASTER) };
}

test('chat message becomes chat event', () => {
  const { f, result } = run('channel.chat.message');
  assert.deepEqual(result, {
    kind: 'chat',
    externalId: 'chat-msg-0001',
    user: VIEWER,
    at: f.meta.timestamp,
  });
});

test('shared chat from another channel is ignored', () => {
  assert.equal(run('channel.chat.message.shared').result, null);
});

test('shared chat source equal to the broadcaster or null counts as chat', () => {
  const same = run('channel.chat.message', { source_broadcaster_user_id: BROADCASTER }).result;
  assert.equal(same?.kind, 'chat');
  const none = run('channel.chat.message', { source_broadcaster_user_id: null }).result;
  assert.equal(none?.kind, 'chat');
});

test('subscribe becomes paid sub with amount 1', () => {
  const { f, result } = run('channel.subscribe');
  assert.deepEqual(result, {
    kind: 'paid',
    type: 'sub',
    externalId: f.meta.messageId,
    user: VIEWER,
    amount: 1,
    at: f.meta.timestamp,
    raw: f.event,
  });
});

test('channel.subscribe with is_gift true becomes a gifted sub', () => {
  const { result } = run('channel.subscribe.gift');
  assert.equal(result?.kind, 'paid');
  if (result?.kind !== 'paid') return;
  assert.equal(result.type, 'sub');
  assert.equal(result.gifted, true);
  assert.equal(result.amount, 1);
});

test('subscription.message becomes paid resub with cumulative months, raw without message', () => {
  const { f, result } = run('channel.subscription.message');
  assert.equal(result?.kind, 'paid');
  if (result?.kind !== 'paid') return;
  assert.equal(result.type, 'resub');
  assert.equal(result.amount, 6);
  assert.equal(result.externalId, f.meta.messageId);
  assert.ok(!('message' in (result.raw as object)));
  const { message: _message, ...rest } = f.event;
  assert.deepEqual(result.raw, rest);
});

test('subscription.gift becomes paid giftsub with total', () => {
  const { result } = run('channel.subscription.gift');
  assert.equal(result?.kind, 'paid');
  if (result?.kind !== 'paid') return;
  assert.equal(result.type, 'giftsub');
  assert.equal(result.amount, 5);
  assert.deepEqual(result.user, VIEWER);
});

test('anonymous subscription.gift has null user', () => {
  const { result } = run('channel.subscription.gift.anonymous');
  assert.equal(result?.kind, 'paid');
  if (result?.kind !== 'paid') return;
  assert.equal(result.amount, 2);
  assert.equal(result.user, null);
});

test('cheer becomes paid cheer with bits, raw without message', () => {
  const { result } = run('channel.cheer');
  assert.equal(result?.kind, 'paid');
  if (result?.kind !== 'paid') return;
  assert.equal(result.type, 'cheer');
  assert.equal(result.amount, 100);
  assert.deepEqual(result.user, VIEWER);
  assert.ok(!('message' in (result.raw as object)));
});

test('anonymous cheer has null user', () => {
  const { result } = run('channel.cheer.anonymous');
  assert.equal(result?.kind, 'paid');
  if (result?.kind !== 'paid') return;
  assert.equal(result.amount, 50);
  assert.equal(result.user, null);
});

test('stream.online uses started_at', () => {
  const { result } = run('stream.online');
  assert.deepEqual(result, { kind: 'streamOnline', startedAt: new Date('2026-11-18T19:30:00Z') });
});

test('stream.offline uses the message timestamp', () => {
  const { f, result } = run('stream.offline');
  assert.deepEqual(result, { kind: 'streamOffline', endedAt: f.meta.timestamp });
});

test('paid externalId is the EventSub message id', () => {
  for (const name of [
    'channel.subscribe',
    'channel.subscription.message',
    'channel.subscription.gift',
    'channel.cheer',
  ]) {
    const { f, result } = run(name);
    assert.equal(result?.kind, 'paid', name);
    if (result?.kind === 'paid') assert.equal(result.externalId, f.meta.messageId, name);
  }
});

test('unknown type or malformed event returns null without throwing', () => {
  const f = load('channel.subscription.gift');
  const meta = f.meta;
  assert.equal(normalize('channel.unknown', f.event, meta, BROADCASTER), null);
  assert.equal(normalize(f.type, null, meta, BROADCASTER), null);
  assert.equal(normalize(f.type, undefined, meta, BROADCASTER), null);
  assert.equal(normalize(f.type, 'text', meta, BROADCASTER), null);
  assert.equal(normalize(f.type, [], meta, BROADCASTER), null);
  assert.equal(normalize(f.type, {}, meta, BROADCASTER), null);
  assert.equal(normalize(f.type, { ...f.event, total: '5' }, meta, BROADCASTER), null);
  assert.equal(normalize(f.type, { ...f.event, total: Number.NaN }, meta, BROADCASTER), null);
  assert.equal(normalize(f.type, { ...f.event, total: Infinity }, meta, BROADCASTER), null);
});

test('malformed events of every known type return null', () => {
  const meta = { messageId: 'm', timestamp: new Date('2026-11-18T20:00:00Z') };
  for (const type of [
    'channel.chat.message',
    'channel.subscribe',
    'channel.subscription.message',
    'channel.subscription.gift',
    'channel.cheer',
    'stream.online',
  ]) {
    for (const bad of [null, {}, 1, 'x']) {
      assert.equal(normalize(type, bad, meta, BROADCASTER), null, `${type} ${JSON.stringify(bad)}`);
    }
  }
});

test('non-anonymous paid event without user fields returns null', () => {
  assert.equal(run('channel.cheer', { user_id: null }).result, null);
  assert.equal(run('channel.subscription.gift', { user_login: undefined }).result, null);
  assert.equal(run('channel.subscribe', { user_name: 5 }).result, null);
});

test('invalid started_at returns null', () => {
  assert.equal(run('stream.online', { started_at: 'not a date' }).result, null);
  assert.equal(run('stream.online', { started_at: 123 }).result, null);
});

test('invalid meta timestamp returns null instead of throwing', () => {
  const f = load('channel.chat.message');
  const bad = { messageId: 'm', timestamp: new Date('nope') };
  assert.equal(normalize(f.type, f.event, bad, BROADCASTER), null);
});
