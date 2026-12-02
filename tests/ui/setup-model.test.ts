import { test } from 'node:test';
import assert from 'node:assert/strict';
import { setupRows, setupSummary, setupLine, clipsRole, installFailureText, type Roles } from '../../ui/screens/setup-model.ts';
import type { SetupItem } from '../../shell/setup-check.ts';

// What checkSetup really produces: OK rows stay installable (the probe does not know better).
const ok = (id: SetupItem['id']): SetupItem => ({ id, label: id, state: 'ok', detail: 'fine', installable: true });
const items: SetupItem[] = [
  ok('python'),
  { id: 'packages', label: 'Python packages', state: 'missing', detail: 'faster-whisper missing', installable: true },
  { id: 'voice', label: 'Voice model', state: 'missing', detail: 'copy it by hand', installable: false },
  { id: 'ffmpeg', label: 'ffmpeg', state: 'missing', detail: 'not found', installable: false, manualUrl: 'https://www.gyan.dev/ffmpeg/builds/' },
  { id: 'gpu', label: 'GPU', state: 'not_needed', detail: 'no NVIDIA card', installable: false },
];
const on: Roles = { streams: true, clips: true };
const off: Roles = { streams: true, clips: false };

test('summary counts missing items for clips', () => {
  assert.equal(setupSummary([ok('python'), items[1]], on), '1 setup item missing for clips');
  assert.equal(setupSummary(items, on), '3 setup items missing for clips');
});

test('summary is null when nothing is missing or clips is off', () => {
  assert.equal(setupSummary([ok('python'), items[4]], on), null);
  assert.equal(setupSummary(items, off), null);
});

test('with clips off every row is muted with the suffix', () => {
  const rows = setupRows(items, off);
  assert.ok(rows.every((r) => r.muted && r.detail.endsWith(' (only needed for clips)')));
  assert.equal(setupRows(items, on).some((r) => r.muted), false);
});

test('row actions: install, manual, none', () => {
  const rows = Object.fromEntries(setupRows(items, on).map((r) => [r.id, r]));
  assert.equal(rows.packages.action, 'install');
  assert.equal(rows.voice.action, null);
  assert.equal(rows.ffmpeg.action, 'manual');
  assert.equal(rows.python.action, null);
  assert.equal(setupRows([{ ...items[3], installable: true }], on)[0].action, 'install');
});

test('an OK or not-needed row never gets an action, even when installable', () => {
  assert.equal(setupRows([ok('python')], on)[0].action, null);
  assert.equal(setupRows([{ ...ok('ffmpeg'), manualUrl: 'https://www.gyan.dev/ffmpeg/builds/' }], on)[0].action, null);
  assert.equal(setupRows([{ ...items[4], installable: true }], on)[0].action, null);
});

test('clipsRole compares processor and this PC case-insensitively', () => {
  assert.equal(clipsRole('wesley-pc', 'WESLEY-PC'), true);
  assert.equal(clipsRole('OTHER', 'WESLEY-PC'), false);
  assert.equal(clipsRole('', ''), false);
  assert.equal(clipsRole(undefined, 'X'), false);
});

test('setupLine shows while the role is unknown, goes away once clips is known off', () => {
  const missing: SetupItem[] = [{ id: 'packages', label: 'p', state: 'missing', detail: 'x', installable: true }];
  assert.equal(setupLine(missing, true, null), '1 setup item missing for clips');
  assert.equal(setupLine(missing, true, true), '1 setup item missing for clips');
  assert.equal(setupLine(missing, true, false), null);
  assert.equal(setupLine(null, true, null), null);
});

test('a Whisper install that timed out says to press Install again (the download resumes)', () => {
  assert.equal(installFailureText('whisper', 'timed out'), 'timed out — press Install again to continue');
  assert.equal(installFailureText('python', 'timed out'), 'timed out');
  assert.equal(installFailureText('whisper', 'failed (exit code 1)'), 'failed (exit code 1)');
});
