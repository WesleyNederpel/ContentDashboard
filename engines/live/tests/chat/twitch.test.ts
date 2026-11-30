import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  normalizeTwitchChat,
  defaultColor,
  emoteUrl,
  TWITCH_CHAT_TYPES,
  twitchChatSink,
  type BadgeResolver,
} from '../../src/chat/twitch.ts';
import type { ChatMessage } from '../../src/chat/types.ts';

function load(name: string): { type: string; event: Record<string, unknown> } {
  const f = JSON.parse(readFileSync(new URL(`../fixtures/eventsub/${name}.json`, import.meta.url), 'utf8'));
  return { type: f.metadata.subscription_type, event: f.payload.event };
}
const noBadges: BadgeResolver = () => null;
const PALETTE = [
  '#FF0000', '#0000FF', '#008000', '#B22222', '#FF7F50', '#9ACD32', '#FF4500', '#2E8B57',
  '#DAA520', '#D2691E', '#5F9EA0', '#1E90FF', '#FF69B4', '#8A2BE2', '#00FF7F',
];

function message(
  name: string,
  badges: BadgeResolver = noBadges,
  patch?: (e: Record<string, unknown>) => void,
): ChatMessage {
  const { type, event } = load(name);
  patch?.(event);
  const r = normalizeTwitchChat(type, event, badges);
  assert.ok(r && 'message' in r, 'expected a message');
  return r.message;
}

test('type set holds the 4 chat-only types', () => {
  assert.deepEqual(
    [...TWITCH_CHAT_TYPES].sort(),
    ['channel.chat.clear', 'channel.chat.clear_user_messages', 'channel.chat.message_delete', 'channel.chat.notification'],
  );
});

test('plain message', () => {
  const m = message('channel.chat.message');
  assert.equal(m.id, 'tw:chat-msg-0001');
  assert.equal(m.platform, 'twitch');
  assert.equal(m.userId, '2002');
  assert.equal(m.name, 'TestKijker');
  assert.equal(m.color, '#FF0000');
  assert.deepEqual(m.parts, [{ kind: 'text', text: 'hallo wereld' }]);
  assert.equal(m.action, false);
  assert.equal(m.mod, false);
  assert.equal(m.reply, null);
  assert.equal(m.streak, null);
});

test('emotes: static, animated, bad id becomes text; cheermote and mention are text', () => {
  const m = message('channel.chat.message.emotes');
  assert.deepEqual(m.parts, [
    { kind: 'text', text: 'hoi ' },
    { kind: 'emote', url: 'https://static-cdn.jtvnw.net/emoticons/v2/25/static/dark/3.0', alt: 'Kappa' },
    { kind: 'text', text: ' ' },
    { kind: 'emote', url: 'https://static-cdn.jtvnw.net/emoticons/v2/emotesv2_abc123/animated/dark/3.0', alt: 'PartyHat' },
    { kind: 'text', text: ' ' },
    { kind: 'text', text: 'Bad' },
    { kind: 'text', text: ' ' },
    { kind: 'text', text: 'cheer100' },
    { kind: 'text', text: ' ' },
    { kind: 'text', text: '@wesley' },
  ]);
});

test('emoteUrl', () => {
  assert.equal(emoteUrl('1', ['static']), 'https://static-cdn.jtvnw.net/emoticons/v2/1/static/dark/3.0');
  assert.equal(emoteUrl('1', ['static', 'animated']), 'https://static-cdn.jtvnw.net/emoticons/v2/1/animated/dark/3.0');
  assert.equal(emoteUrl('1', undefined), 'https://static-cdn.jtvnw.net/emoticons/v2/1/static/dark/3.0');
});

test('name gets login suffix only when it differs', () => {
  const jp = message('channel.chat.message', noBadges, (e) => {
    e.chatter_user_name = 'ジョン';
    e.chatter_user_login = 'john_jp';
  });
  assert.equal(jp.name, 'ジョン (john_jp)');
  const same = message('channel.chat.message', noBadges, (e) => {
    e.chatter_user_name = 'WesleyNederpel';
    e.chatter_user_login = 'wesleynederpel';
  });
  assert.equal(same.name, 'WesleyNederpel');
});

test('colour falls back to a stable palette colour', () => {
  const a = message('channel.chat.message', noBadges, (e) => (e.color = ''));
  const b = message('channel.chat.message', noBadges, (e) => (e.color = 'rood'));
  assert.ok(PALETTE.includes(a.color));
  assert.equal(a.color, b.color);
  assert.equal(a.color, defaultColor('2002'));
  for (const id of ['1', '22', 'abc', '99999999']) assert.ok(PALETTE.includes(defaultColor(id)));
});

test('/me strips the wrapper and sets action', () => {
  const m = message('channel.chat.message.action');
  assert.equal(m.action, true);
  assert.deepEqual(m.parts, [{ kind: 'text', text: 'waves hello' }]);
});

test('badges are resolved, mod flag set, null badges dropped', () => {
  const resolver: BadgeResolver = (set, id) => (set === 'moderator' ? { url: `u/${set}/${id}`, title: 'Mod' } : null);
  const m = message('channel.chat.message', resolver, (e) => {
    e.badges = [
      { set_id: 'moderator', id: '1', info: '' },
      { set_id: 'unknown', id: '1', info: '' },
    ];
  });
  assert.deepEqual(m.badges, [{ url: 'u/moderator/1', title: 'Mod' }]);
  assert.equal(m.mod, true);
  const none = message('channel.chat.message', noBadges, (e) => {
    e.badges = [{ set_id: 'moderator', id: '1', info: '' }];
  });
  assert.deepEqual(none.badges, []);
  assert.equal(none.mod, true);
});

test('reply keeps the body as sent', () => {
  const m = message('channel.chat.message.reply');
  assert.deepEqual(m.reply, { name: 'Wesley', text: '@TestKijker wat zei je?' });
});

test('shared chat message is kept', () => {
  const m = message('channel.chat.message.shared');
  assert.equal(m.id, 'tw:chat-msg-0001');
});

test('removals', () => {
  const del = load('channel.chat.message_delete');
  assert.deepEqual(normalizeTwitchChat(del.type, del.event, noBadges), { removal: { by: 'id', id: 'tw:chat-msg-0001' } });
  const usr = load('channel.chat.clear_user_messages');
  assert.deepEqual(normalizeTwitchChat(usr.type, usr.event, noBadges), {
    removal: { by: 'user', platform: 'twitch', userId: '2002' },
  });
  const all = load('channel.chat.clear');
  assert.deepEqual(normalizeTwitchChat(all.type, all.event, noBadges), { removal: { by: 'all', platform: 'twitch' } });
});

// Docs: https://dev.twitch.tv/docs/eventsub/reference/chat - notice_type 'watch_streak', count in event.watch_streak.streak_count
test('watch streak notice', () => {
  const m = message('channel.chat.notification.watch_streak');
  assert.equal(m.streak, 7);
  assert.deepEqual(m.parts, []);
  assert.equal(m.id, 'tw:notif-0001');
  assert.equal(m.name, 'TestKijker');
});

test('other notice types are null', () => {
  const { type, event } = load('channel.chat.notification.watch_streak');
  assert.equal(normalizeTwitchChat(type, { ...event, notice_type: 'sub' }, noBadges), null);
  assert.equal(normalizeTwitchChat(type, { ...event, watch_streak: { streak_count: 'x' } }, noBadges), null);
});

test('broken payloads are null', () => {
  const { type, event } = load('channel.chat.message');
  assert.equal(normalizeTwitchChat(type, null, noBadges), null);
  assert.equal(normalizeTwitchChat(type, 'x', noBadges), null);
  assert.equal(normalizeTwitchChat('channel.follow', event, noBadges), null);
  assert.equal(normalizeTwitchChat(type, { ...event, message_id: undefined }, noBadges), null);
  assert.equal(normalizeTwitchChat(type, { ...event, chatter_user_id: undefined }, noBadges), null);
  assert.equal(normalizeTwitchChat(type, { ...event, message: { text: 'x' } }, noBadges), null);
  assert.equal(normalizeTwitchChat('channel.chat.message_delete', {}, noBadges), null);
  assert.equal(normalizeTwitchChat('channel.chat.clear_user_messages', {}, noBadges), null);
});

test('twitchChatSink routes messages and removals to the hub and ignores unknown events', () => {
  const calls: string[] = [];
  const hub = {
    add: (m: ChatMessage) => calls.push(`add:${m.id}`),
    remove: (r: { by: string }) => calls.push(`remove:${r.by}`),
  };
  const sink = twitchChatSink(hub, noBadges);
  const msg = load('channel.chat.message');
  sink(msg.type, msg.event);
  sink('channel.chat.clear', {});
  sink('channel.something.else', {});
  assert.equal(calls.length, 2);
  assert.ok(calls[0]!.startsWith('add:'));
  assert.equal(calls[1], 'remove:all');
});
