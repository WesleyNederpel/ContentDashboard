import { test, mock } from 'node:test';
import assert from 'node:assert/strict';
import { PlayCoordinator, type OverlayLink } from '../../src/server/play.ts';

function link(): OverlayLink & { sent: Array<{ type: string; id: string; test: boolean }> } {
  const sent: Array<{ type: string; id: string; test: boolean }> = [];
  return { sent, send: (d: string) => void sent.push(JSON.parse(d)) };
}

test('no overlays: noOverlay', async () => {
  const c = new PlayCoordinator({ timeoutMs: 2000 });
  assert.deepEqual(await c.play(), { ok: false, reason: 'noOverlay' });
});

test('one overlay answers ok: ok, and it received a play message', async () => {
  const c = new PlayCoordinator({ timeoutMs: 2000 });
  const a = link();
  c.add(a);
  const p = c.play();
  assert.equal(a.sent.length, 1);
  assert.equal(a.sent[0]!.type, 'play');
  assert.equal(a.sent[0]!.test, true);
  c.reply(a, { type: 'playResult', id: a.sent[0]!.id, ok: true });
  assert.deepEqual(await p, { ok: true });
});

test('two overlays: notActive then ok resolves ok', async () => {
  const c = new PlayCoordinator({ timeoutMs: 2000 });
  const a = link();
  const b = link();
  c.add(a);
  c.add(b);
  const p = c.play();
  c.reply(a, { type: 'playResult', id: a.sent[0]!.id, ok: false, reason: 'notActive' });
  c.reply(b, { type: 'playResult', id: b.sent[0]!.id, ok: true });
  assert.deepEqual(await p, { ok: true });
});

test('all answer failure: the first reason', async () => {
  const c = new PlayCoordinator({ timeoutMs: 2000 });
  const a = link();
  const b = link();
  c.add(a);
  c.add(b);
  const p = c.play();
  c.reply(a, { type: 'playResult', id: a.sent[0]!.id, ok: false, reason: 'streaming' });
  c.reply(b, { type: 'playResult', id: b.sent[0]!.id, ok: false, reason: 'notActive' });
  assert.deepEqual(await p, { ok: false, reason: 'streaming' });
});

test('no answer within the timeout: timeout', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  try {
    const c = new PlayCoordinator({ timeoutMs: 2000 });
    c.add(link());
    const p = c.play();
    mock.timers.tick(1999);
    mock.timers.tick(1);
    assert.deepEqual(await p, { ok: false, reason: 'timeout' });
  } finally {
    mock.timers.reset();
  }
});

test('replies with a wrong id or from an unknown link are ignored', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  try {
    const c = new PlayCoordinator({ timeoutMs: 2000 });
    const a = link();
    c.add(a);
    const p = c.play();
    c.reply(a, { type: 'playResult', id: 'nope', ok: true });
    c.reply(link(), { type: 'playResult', id: a.sent[0]!.id, ok: true });
    c.reply(a, 'garbage');
    c.reply(a, { type: 'playResult', id: a.sent[0]!.id, ok: 'yes' });
    mock.timers.tick(2000);
    assert.deepEqual(await p, { ok: false, reason: 'timeout' });
  } finally {
    mock.timers.reset();
  }
});

test('a removed overlay no longer counts', async () => {
  const c = new PlayCoordinator({ timeoutMs: 2000 });
  const a = link();
  c.add(a);
  assert.equal(c.count, 1);
  c.remove(a);
  assert.equal(c.count, 0);
  assert.deepEqual(await c.play(), { ok: false, reason: 'noOverlay' });
});

test('overlapping plays resolve independently', async () => {
  const c = new PlayCoordinator({ timeoutMs: 2000 });
  const a = link();
  c.add(a);
  const p1 = c.play();
  const p2 = c.play();
  assert.notEqual(a.sent[0]!.id, a.sent[1]!.id);
  c.reply(a, { type: 'playResult', id: a.sent[1]!.id, ok: false, reason: 'notActive' });
  c.reply(a, { type: 'playResult', id: a.sent[0]!.id, ok: true });
  assert.deepEqual(await p1, { ok: true });
  assert.deepEqual(await p2, { ok: false, reason: 'notActive' });
});

test('a busy reply resolves with reason busy', async () => {
  const c = new PlayCoordinator({ timeoutMs: 2000 });
  const a = link();
  c.add(a);
  const p = c.play();
  c.reply(a, { type: 'playResult', id: a.sent[0]!.id, ok: false, reason: 'busy' });
  assert.deepEqual(await p, { ok: false, reason: 'busy' });
});
