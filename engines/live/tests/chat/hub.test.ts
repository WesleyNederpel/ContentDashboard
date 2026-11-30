import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ChatHub } from '../../src/chat/hub.ts';
import type { ChatFrame, ChatMessage, Platform } from '../../src/chat/types.ts';

function msg(id: string, platform: Platform = 'twitch', userId = 'u1'): ChatMessage {
  return {
    id,
    platform,
    userId,
    name: 'Naam',
    color: '#ffffff',
    badges: [],
    mod: false,
    action: false,
    reply: null,
    parts: [{ kind: 'text', text: 'hoi' }],
    streak: null,
  };
}

test('keeps only the last 50', () => {
  const hub = new ChatHub();
  for (let i = 0; i < 60; i++) hub.add(msg(`tw:${i}`));
  const h = hub.history();
  assert.equal(h.length, 50);
  assert.equal(h[0]!.id, 'tw:10');
  assert.equal(h[49]!.id, 'tw:59');
});

test('remove by id', () => {
  const hub = new ChatHub();
  hub.add(msg('tw:1'));
  hub.add(msg('tw:2'));
  hub.remove({ by: 'id', id: 'tw:1' });
  assert.deepEqual(hub.history().map((m) => m.id), ['tw:2']);
});

test('remove by user only hits that platform and userId', () => {
  const hub = new ChatHub();
  hub.add(msg('tw:1', 'twitch', 'a'));
  hub.add(msg('tw:2', 'twitch', 'b'));
  hub.add(msg('yt:1', 'youtube', 'a'));
  hub.remove({ by: 'user', platform: 'twitch', userId: 'a' });
  assert.deepEqual(hub.history().map((m) => m.id), ['tw:2', 'yt:1']);
});

test('remove by all keeps other platforms', () => {
  const hub = new ChatHub();
  hub.add(msg('tw:1'));
  hub.add(msg('yt:1', 'youtube'));
  hub.remove({ by: 'all', platform: 'twitch' });
  assert.deepEqual(hub.history().map((m) => m.id), ['yt:1']);
});

test('broadcasts add and remove frames; unsubscribe stops delivery', () => {
  const hub = new ChatHub();
  const frames: ChatFrame[] = [];
  const unsub = hub.subscribe((f) => frames.push(f));
  const m = msg('tw:1');
  hub.add(m);
  hub.remove({ by: 'id', id: 'tw:1' });
  assert.deepEqual(frames, [
    { type: 'chat', message: m },
    { type: 'chatRemove', removal: { by: 'id', id: 'tw:1' } },
  ]);
  unsub();
  hub.add(msg('tw:2'));
  assert.equal(frames.length, 2);
});

test('a throwing subscriber does not block others', () => {
  const hub = new ChatHub();
  const got: ChatFrame[] = [];
  hub.subscribe(() => {
    throw new Error('boom');
  });
  hub.subscribe((f) => got.push(f));
  hub.add(msg('tw:1'));
  assert.equal(got.length, 1);
  assert.equal(hub.history().length, 1);
});

test('duplicate id is ignored', () => {
  const hub = new ChatHub();
  const frames: ChatFrame[] = [];
  hub.subscribe((f) => frames.push(f));
  hub.add(msg('tw:1'));
  hub.add(msg('tw:1'));
  assert.equal(hub.history().length, 1);
  assert.equal(frames.length, 1);
});
