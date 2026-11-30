import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderMessage, safeImageUrl, type ViewNode } from '../../web/chat/render.ts';
import type { ChatMessage } from '../../src/chat/types.ts';

function msg(over: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: 'tw:1', platform: 'twitch', userId: 'u1', name: 'Wesley', color: '#ff0000', badges: [], mod: false,
    action: false, reply: null, parts: [{ kind: 'text', text: 'hoi' }], streak: null, ...over,
  };
}
const kids = (n: ViewNode) => n.children ?? [];
const hasClass = (n: ViewNode, c: string) => (n.className ?? '').split(' ').includes(c);

test('plain message: icon, name, colon, text', () => {
  const n = renderMessage(msg());
  assert.equal(n.tag, 'div');
  assert.ok(hasClass(n, 'msg'));
  const [icon, name, colon, text] = kids(n);
  assert.deepEqual(icon, { tag: 'img', className: 'icon', attrs: { src: '/chat/icons/twitch.svg', alt: '' } });
  assert.equal(name!.className, 'name');
  assert.equal(name!.text, 'Wesley');
  assert.equal(name!.style?.color, '#ff0000');
  assert.equal(colon!.className, 'colon');
  assert.equal(colon!.text, ': ');
  assert.equal(text!.tag, 'span');
  assert.equal(text!.text, 'hoi');
  assert.equal(kids(n).length, 4);
});

test('youtube uses the youtube icon', () => {
  const [icon] = kids(renderMessage(msg({ platform: 'youtube' })));
  assert.equal(icon!.attrs?.src, '/chat/icons/youtube.svg');
});

test('emote becomes img.emote, unsafe emote url is omitted', () => {
  const ok = 'https://static-cdn.jtvnw.net/emoticons/v2/25/default/dark/3.0';
  const n = renderMessage(
    msg({ parts: [{ kind: 'emote', url: ok, alt: 'Kappa' }, { kind: 'emote', url: 'https://evil.example/x.png', alt: 'bad' }] }),
  );
  const em = kids(n).filter((c) => c.className === 'emote');
  assert.equal(em.length, 1);
  assert.deepEqual(em[0], { tag: 'img', className: 'emote', attrs: { src: ok, alt: 'Kappa' } });
});

test('badges render as img.badge after the icon, unsafe ones dropped', () => {
  const b = 'https://static-cdn.jtvnw.net/badges/v1/abc/1';
  const n = renderMessage(msg({ badges: [{ url: b, title: 'Moderator' }, { url: 'javascript:alert(1)', title: 'x' }] }));
  const badges = kids(n).filter((c) => c.className === 'badge');
  assert.equal(badges.length, 1);
  assert.deepEqual(badges[0], { tag: 'img', className: 'badge', attrs: { src: b, alt: 'Moderator', title: 'Moderator' } });
  assert.equal(kids(n)[1], badges[0]);
});

test('/me action colours the message spans', () => {
  const text = kids(renderMessage(msg({ action: true })))[3]!;
  assert.equal(text.style?.color, '#ff0000');
});

test('mod adds class mod to the name', () => {
  const name = kids(renderMessage(msg({ mod: true })))[1]!;
  assert.equal(name.className, 'name mod');
});

test('reply line comes first and message div second', () => {
  const n = renderMessage(msg({ reply: { name: 'Ann', text: 'wat?' } }));
  assert.equal(n.className, 'item');
  const [reply, m] = kids(n);
  assert.equal(reply!.className, 'reply');
  assert.equal(reply!.text, 'Ann: wat?');
  assert.ok(hasClass(m!, 'msg'));
});

test('streak line has exact Dutch text', () => {
  const n = renderMessage(msg({ streak: 7 }));
  assert.ok(hasClass(n, 'streak'));
  assert.ok(hasClass(n, 'msg'));
  assert.deepEqual(kids(n), [
    { tag: 'strong', text: 'Wesley' },
    { tag: 'span', text: ' kijkt al ' },
    { tag: 'strong', text: '7' },
    { tag: 'span', text: ' streams op rij!' },
  ]);
});

test('html in text stays a text node', () => {
  const evil = '<img src=x onerror=alert(1)>';
  const t = kids(renderMessage(msg({ parts: [{ kind: 'text', text: evil }] })))[3]!;
  assert.equal(t.tag, 'span');
  assert.equal(t.text, evil);
  assert.equal(t.children, undefined);
});

test('safeImageUrl', () => {
  assert.equal(safeImageUrl('https://static-cdn.jtvnw.net/a/b'), 'https://static-cdn.jtvnw.net/a/b');
  assert.equal(safeImageUrl('/chat/icons/twitch.svg'), '/chat/icons/twitch.svg');
  assert.equal(safeImageUrl('javascript:alert(1)'), null);
  assert.equal(safeImageUrl('http://static-cdn.jtvnw.net/a'), null);
  assert.equal(safeImageUrl('https://evil.example/a'), null);
  assert.equal(safeImageUrl('https://static-cdn.jtvnw.net.evil.example/a'), null);
  assert.equal(safeImageUrl('//evil.example/chat/icons/x'), null);
  assert.equal(safeImageUrl('/chat/icons/../../etc'), null);
  assert.equal(safeImageUrl(''), null);
});
