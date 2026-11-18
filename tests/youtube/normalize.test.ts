import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { normalizeYouTubeItem } from '../../src/youtube/normalize.ts';
import { YOUTUBE_ROLE_COLORS } from '../../src/chat/colors.ts';

function load(name: string): Record<string, any> {
  return JSON.parse(readFileSync(new URL(`../fixtures/youtube/${name}.json`, import.meta.url), 'utf8'));
}
function msg(name: string) {
  const r = normalizeYouTubeItem(load(name));
  assert.ok(r && 'message' in r, `${name} should normalise to a message`);
  return r.message;
}

test('plain text message', () => {
  assert.deepEqual(msg('text.plain'), {
    id: 'yt:msg-1',
    platform: 'youtube',
    userId: 'UCauthor0000000000000001',
    name: 'Kijker Een',
    color: YOUTUBE_ROLE_COLORS.default,
    badges: [],
    mod: false,
    action: false,
    reply: null,
    parts: [{ kind: 'text', text: 'Hallo allemaal!' }],
    streak: null,
  });
});

test('owner wins over moderator and member', () => {
  const m = msg('text.owner');
  assert.equal(m.color, YOUTUBE_ROLE_COLORS.owner);
  assert.deepEqual(m.badges, [
    { url: '/chat/icons/yt-owner.svg', title: 'Kanaaleigenaar' },
    { url: '/chat/icons/yt-moderator.svg', title: 'Moderator' },
    { url: '/chat/icons/yt-member.svg', title: 'Lid' },
  ]);
  assert.equal(m.mod, true);
});

test('moderator', () => {
  const m = msg('text.moderator');
  assert.equal(m.color, YOUTUBE_ROLE_COLORS.moderator);
  assert.deepEqual(m.badges, [{ url: '/chat/icons/yt-moderator.svg', title: 'Moderator' }]);
  assert.equal(m.mod, true);
});

test('member', () => {
  const m = msg('text.member');
  assert.equal(m.color, YOUTUBE_ROLE_COLORS.member);
  assert.deepEqual(m.badges, [{ url: '/chat/icons/yt-member.svg', title: 'Lid' }]);
  assert.equal(m.mod, false);
});

test('verified badge keeps the default colour', () => {
  const m = msg('text.verified');
  assert.equal(m.color, YOUTUBE_ROLE_COLORS.default);
  assert.deepEqual(m.badges, [{ url: '/chat/icons/yt-verified.svg', title: 'Geverifieerd' }]);
});

test('HTML in displayMessage stays plain text', () => {
  assert.deepEqual(msg('text.html').parts, [{ kind: 'text', text: '<b>vet</b> & <script>x</script>' }]);
});

test('empty displayMessage is null', () => {
  assert.equal(normalizeYouTubeItem(load('text.empty')), null);
});

test('missing author details is null', () => {
  assert.equal(normalizeYouTubeItem(load('text.no-author')), null);
});

test('missing id, snippet or type is null', () => {
  const noId = load('text.plain');
  delete noId.id;
  assert.equal(normalizeYouTubeItem(noId), null);
  const noSnippet = load('text.plain');
  delete noSnippet.snippet;
  assert.equal(normalizeYouTubeItem(noSnippet), null);
  const noType = load('text.plain');
  delete noType.snippet.type;
  assert.equal(normalizeYouTubeItem(noType), null);
  for (const bad of [null, undefined, 'x', 3, [], {}]) assert.equal(normalizeYouTubeItem(bad), null);
});

test('non-string displayMessage, empty channelId or missing name is null', () => {
  const a = load('text.plain');
  a.snippet.displayMessage = 5;
  assert.equal(normalizeYouTubeItem(a), null);
  const b = load('text.plain');
  b.authorDetails.channelId = '';
  assert.equal(normalizeYouTubeItem(b), null);
  const c = load('text.plain');
  delete c.authorDetails.displayName;
  assert.equal(normalizeYouTubeItem(c), null);
});

test('messageDeletedEvent removes by prefixed id', () => {
  assert.deepEqual(normalizeYouTubeItem(load('deleted')), { removal: { by: 'id', id: 'yt:msg-1' } });
});

test('deleted event without deletedMessageId is null', () => {
  const i = load('deleted');
  delete i.snippet.messageDeletedDetails;
  assert.equal(normalizeYouTubeItem(i), null);
});

test('userBannedEvent removes by the same channelId messages use as userId', () => {
  const r = normalizeYouTubeItem(load('banned'));
  assert.deepEqual(r, { removal: { by: 'user', platform: 'youtube', userId: 'UCauthor0000000000000001' } });
  assert.equal(msg('text.plain').userId, 'UCauthor0000000000000001');
});

test('banned event without bannedUserDetails is null', () => {
  const i = load('banned');
  delete i.snippet.userBannedDetails.bannedUserDetails;
  assert.equal(normalizeYouTubeItem(i), null);
});

test('super chat and other types are ignored', () => {
  assert.equal(normalizeYouTubeItem(load('superchat')), null);
  const i = load('text.plain');
  i.snippet.type = 'newSponsorEvent';
  assert.equal(normalizeYouTubeItem(i), null);
});
