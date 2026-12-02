import { test } from 'node:test';
import assert from 'node:assert/strict';
import { homeBoard, type HomeInput, type HomeCard } from '../../ui/screens/home-model.ts';

const running = [
  { name: 'live', state: 'running' },
  { name: 'clip', state: 'running' },
];
const base: HomeInput = {
  engines: running,
  live: { twitch: 'ok', session: null },
  claude: { active: true, at: 1 },
  discord: { on: true, status: 'connected', has_token: true, channel: true, user: true },
  review: [],
  posting: { date: '2026-12-01', n: 0, why: '', clips: [], left_out: [], approved: [], due: [] },
  now: Date.parse('2026-12-01T10:00:00+01:00'),
};
const card = (input: HomeInput, id: HomeCard['id']): HomeCard => {
  const c = homeBoard(input).find((x) => x.id === id);
  assert.ok(c, `card ${id}`);
  return c;
};

test('live card: an open session is Live now, none is Offline', () => {
  const on = card({ ...base, live: { session: { id: 4, title: 'Stream' } } }, 'live');
  assert.equal(on.value, 'Live now');
  assert.equal(on.tone, 'ok');
  assert.equal(on.goTo, 'live');
  const off = card(base, 'live');
  assert.equal(off.value, 'Offline');
  assert.equal(off.tone, 'off');
});

test('live card: engine not running says so', () => {
  const c = card({ ...base, engines: [{ name: 'live', state: 'crashed' }, running[1]], live: null }, 'live');
  assert.equal(c.value, 'The live engine is not running');
  assert.equal(c.tone, 'off');
});

test('claude card', () => {
  assert.equal(card(base, 'claude').value, 'Claude active');
  assert.equal(card(base, 'claude').tone, 'ok');
  const w = card({ ...base, claude: { active: false, at: null } }, 'claude');
  assert.equal(w.value, 'Waiting for Claude (open a session)');
  assert.equal(w.tone, 'warn');
});

test('discord card', () => {
  assert.equal(card(base, 'discord').value, 'Connected');
  assert.equal(card(base, 'discord').tone, 'ok');
  assert.equal(card({ ...base, discord: { on: false, status: 'off' } }, 'discord').value, 'Off');
  const bad = card({ ...base, discord: { on: true, status: 'not installed' } }, 'discord');
  assert.equal(bad.tone, 'warn');
  assert.equal(bad.detail, 'not installed');
});

test('review card counts previews waiting and links to review', () => {
  const c = card({ ...base, review: [{ state: 'preview' }, { state: 'preview' }, { state: 'preview' }, { state: 'feedback' }] }, 'review');
  assert.equal(c.value, '3 waiting');
  assert.equal(c.goTo, 'review');
  assert.equal(c.tone, 'warn');
  assert.equal(card(base, 'review').value, 'Nothing waiting');
  assert.equal(card(base, 'review').tone, 'ok');
});

test('posts card shows the next slot and the clip', () => {
  const posting = {
    ...base.posting!,
    clips: [
      { name: 'late', slot: '19:30', slot_at: '2026-12-01T19:30:00+01:00', platforms: ['tiktok'] },
      { name: 'soon', slot: '12:15', slot_at: '2026-12-01T12:15:00+01:00', platforms: ['tiktok'] },
      { name: 'past', slot: '08:00', slot_at: '2026-12-01T08:00:00+01:00', platforms: ['tiktok'] },
    ],
  };
  const c = card({ ...base, posting }, 'posts');
  assert.equal(c.value, '12:15 soon');
  assert.equal(c.detail, '3 clips today');
  assert.equal(card(base, 'posts').value, 'Nothing planned today');
  assert.equal(card({ ...base, posting: null }, 'posts').value, 'No list for today');
});

test('engines card summarises both engines and flags a problem', () => {
  assert.equal(card(base, 'engines').tone, 'ok');
  const c = card({ ...base, engines: [running[0], { name: 'clip', state: 'crashed', reason: 'exit code 1' }] }, 'engines');
  assert.equal(c.tone, 'bad');
  assert.match(c.detail ?? '', /Clip engine: Crashed/);
});

test('no setup card while everything is fine', () => {
  assert.equal(homeBoard(base).some((c) => c.id === 'setup-check'), false);
});

test('setup card carries the clip engine reason', () => {
  const c = card({ ...base, engines: [running[0], { name: 'clip', state: 'missing_runtime', reason: 'Python 3.12 not found' }] }, 'setup');
  assert.equal(c.tone, 'bad');
  assert.equal(c.detail, 'Python 3.12 not found');
  assert.equal(c.goTo, 'settings');
});

test('clip answers null while the clip engine is off: not an error', () => {
  const input: HomeInput = {
    ...base,
    engines: [running[0], { name: 'clip', state: 'off' }],
    claude: null,
    discord: null,
    review: null,
    posting: null,
  };
  for (const id of ['claude', 'discord', 'review', 'posts'] as const) {
    const c = card(input, id);
    assert.equal(c.value, 'Clip engine not running', id);
    assert.equal(c.tone, 'off', id);
  }
  assert.equal(card(input, 'live').value, 'Offline');
});

test('clip engine running but one answer missing is flagged, not hidden', () => {
  assert.equal(card({ ...base, claude: null }, 'claude').tone, 'warn');
  assert.equal(card({ ...base, review: null }, 'review').tone, 'warn');
});

test('posts card: every slot passed says No more posts today, not a past slot', () => {
  const posting = {
    ...base.posting!,
    clips: [{ name: 'past', slot: '08:00', slot_at: '2026-12-01T08:00:00+01:00', platforms: ['tiktok'] }],
  };
  const c = card({ ...base, posting }, 'posts');
  assert.equal(c.value, 'No more posts today');
  assert.equal(c.tone, 'off');
  assert.equal(c.detail, '1 clip today');
});

test('engines card: the real not-configured clip engine is a problem, not All running', () => {
  const engines = [running[0], { name: 'clip', state: 'off', reason: 'not configured' }];
  const c = card({ ...base, engines }, 'engines');
  assert.notEqual(c.value, 'All running');
  assert.equal(c.value, 'Clip engine off');
  assert.equal(c.tone, 'warn');
  const s = card({ ...base, engines }, 'setup');
  assert.equal(s.value, 'Choose the ClipEditor folder');
  assert.equal(s.goTo, 'settings');
  assert.equal(s.tone, 'warn');
});

test('engines card: off without a reason (switched off on purpose) stays quiet', () => {
  const c = card({ ...base, engines: [running[0], { name: 'clip', state: 'off' }] }, 'engines');
  assert.equal(c.value, 'All running');
  assert.equal(homeBoard({ ...base, engines: [running[0], { name: 'clip', state: 'off' }] }).some((x) => x.id === 'setup'), false);
});

test('setup problems card appears only with a summary', () => {
  assert.equal(homeBoard(base).some((c) => c.id === 'setup-check'), false);
  const c = card({ ...base, setupSummary: '2 setup items missing for clips' }, 'setup-check');
  assert.equal(c.value, '2 setup items missing for clips');
  assert.equal(c.tone, 'warn');
  assert.equal(c.goTo, 'settings');
  assert.equal(homeBoard({ ...base, setupSummary: null }).some((c) => c.id === 'setup-check'), false);
});
