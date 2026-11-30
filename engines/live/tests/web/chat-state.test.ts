import { test } from 'node:test';
import assert from 'node:assert/strict';
import { applyFrame } from '../../web/chat/state.ts';
import type { ChatMessage } from '../../src/chat/types.ts';

function msg(id: string, over: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id, platform: 'twitch', userId: 'u1', name: 'Naam', color: '#ffffff', badges: [], mod: false,
    action: false, reply: null, parts: [{ kind: 'text', text: id }], streak: null, ...over,
  };
}
const ids = (l: ChatMessage[]) => l.map((m) => m.id);

test('chat appends, ignores existing id', () => {
  let l = applyFrame([], { type: 'chat', message: msg('a') });
  l = applyFrame(l, { type: 'chat', message: msg('b') });
  l = applyFrame(l, { type: 'chat', message: msg('a') });
  assert.deepEqual(ids(l), ['a', 'b']);
});

test('a non-empty history after reconnect is authoritative: messages deleted meanwhile disappear', () => {
  // 'a' was deleted on the server while the page was disconnected; it must not linger.
  const l = applyFrame([msg('a'), msg('b')], { type: 'chatHistory', messages: [msg('b'), msg('c'), msg('d')] });
  assert.deepEqual(ids(l), ['b', 'c', 'd']);
});

test('an empty history (app restarted) keeps the current list', () => {
  const base = [msg('a'), msg('b')];
  assert.deepEqual(ids(applyFrame(base, { type: 'chatHistory', messages: [] })), ['a', 'b']);
});

test('history into empty list', () => {
  assert.deepEqual(ids(applyFrame([], { type: 'chatHistory', messages: [msg('x'), msg('x'), msg('y')] })), ['x', 'y']);
});

test('limit keeps the last 50', () => {
  let l: ChatMessage[] = [];
  for (let i = 0; i < 60; i++) l = applyFrame(l, { type: 'chat', message: msg(`m${i}`) });
  assert.equal(l.length, 50);
  assert.equal(l[0]!.id, 'm10');
  assert.equal(l[49]!.id, 'm59');
  assert.equal(applyFrame(l, { type: 'chat', message: msg('z') }, 5).length, 5);
});

test('history is trimmed too', () => {
  const l = applyFrame([], { type: 'chatHistory', messages: Array.from({ length: 70 }, (_, i) => msg(`h${i}`)) });
  assert.equal(l.length, 50);
  assert.equal(l[0]!.id, 'h20');
});

test('removals by id, user, all', () => {
  const base = [
    msg('tw:1', { userId: 'a' }), msg('tw:2', { userId: 'b' }), msg('tw:3', { userId: 'a' }),
    msg('yt:1', { platform: 'youtube', userId: 'a' }),
  ];
  assert.deepEqual(ids(applyFrame(base, { type: 'chatRemove', removal: { by: 'id', id: 'tw:2' } })), ['tw:1', 'tw:3', 'yt:1']);
  assert.deepEqual(
    ids(applyFrame(base, { type: 'chatRemove', removal: { by: 'user', platform: 'twitch', userId: 'a' } })),
    ['tw:2', 'yt:1'],
  );
  assert.deepEqual(ids(applyFrame(base, { type: 'chatRemove', removal: { by: 'all', platform: 'twitch' } })), ['yt:1']);
});

test('does not mutate the input list', () => {
  const base = [msg('a')];
  applyFrame(base, { type: 'chat', message: msg('b') });
  assert.deepEqual(ids(base), ['a']);
});
