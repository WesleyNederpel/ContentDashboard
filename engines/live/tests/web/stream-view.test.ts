import { test } from 'node:test';
import assert from 'node:assert/strict';
import { dragonMarkup, MIN_LENGTH } from '../../web/stream/dragon.ts';
import { goalText, labelViews, nameColor, parseScene, renderChatLine } from '../../web/stream/view.ts';
import { parseEuros } from '../../web/panel/model.ts';
import type { ChatMessage } from '../../src/chat/types.ts';

const msg = (over: Partial<ChatMessage> = {}): ChatMessage => ({
  id: 'tw:1', platform: 'twitch', userId: '7', name: 'Emma', color: '#0000ff', badges: [], mod: false, action: false, reply: null,
  parts: [{ kind: 'text', text: 'hoi <b>' }, { kind: 'emote', url: 'https://evil.test/x.png', alt: 'x' }, { kind: 'emote', url: 'https://static-cdn.jtvnw.net/e.png', alt: 'Kappa' }],
  streak: null, ...over,
});

test('parseScene knows the scenes and falls back to facecam', () => {
  assert.deepEqual(parseScene('?scene=wos&demo=1'), { scene: 'wos', demo: true });
  assert.deepEqual(parseScene('?scene=x'), { scene: 'facecam', demo: false });
});

test('goalText: whole euros rounded down, part capped, unknown count is a dash', () => {
  assert.deepEqual(goalText({ title: '', target: 250_000, current: 154_599 }, true), { current: '€1.545', target: '2.500', part: 154_599 / 250_000 });
  assert.equal(goalText({ title: '', target: 75, current: 90 }, false).part, 1);
  assert.deepEqual(goalText({ title: '', target: 75, current: null }, false), { current: '–', target: '75', part: 0 });
});

test('labelViews skips what is unknown and names anonymous supporters', () => {
  assert.deepEqual(labelViews({ follower: null, sub: null, donation: { name: null, amount: 500 }, bits: { name: 'A', amount: 1500 } }), [
    { key: 'donation', label: 'Laatste donatie', name: 'Anoniem', amount: '€5,00' },
    { key: 'bits', label: 'Laatste bits', name: 'A', amount: '1.500' },
  ]);
});

test('renderChatLine: text stays text, foreign images are dropped, bots have no colour', () => {
  const line = renderChatLine(msg());
  assert.deepEqual(line.children!.map((c) => c.text ?? c.attrs!.src), ['Emma', ': ', 'hoi <b>', 'https://static-cdn.jtvnw.net/e.png']);
  assert.equal(line.children![0]!.style!.color, nameColor('7'));
  const bot = renderChatLine(msg({ name: 'DonoLinkNL' }));
  assert.equal(bot.className, 'msg bot');
  assert.equal(bot.children![0]!.style, undefined);
});

test('the dragon never gets shorter than its head', () => {
  assert.equal(dragonMarkup(0), dragonMarkup(MIN_LENGTH));
  assert.notEqual(dragonMarkup(200), dragonMarkup(201));
});

test('parseEuros reads Dutch amounts', () => {
  for (const [s, c] of [['2.500', 250_000], ['€ 1.545,50', 154_550], ['12.5', 1250], ['1500', 150_000], ['0', 0]] as const) assert.equal(parseEuros(s), c, s);
  for (const s of ['', 'abc', '-5', '1,234', '1.2.3']) assert.ok(Number.isNaN(parseEuros(s)), s);
});
