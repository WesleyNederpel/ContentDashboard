import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  activityRows,
  activitySteps,
  candidateRows,
  detailKind,
  fetchView,
  momentRows,
  parseVodInput,
  pollDelay,
  processBody,
  processorView,
  streamBusy,
  streamChip,
  streamList,
  twitchAt,
} from '../../ui/screens/activity-model.ts';

const row = (over: Record<string, unknown> = {}) => ({
  kind: 'stream', id: '123', title: 'Stream A', date: '2026-11-01', kept: 0, step: 'intake', waiting_claude: false, error: null, retry: null, failed: [], ...over,
});

test('each status gets the old chip text and class', () => {
  assert.deepEqual(streamChip('candidates'), { text: 'candidates', cls: 'status-candidates', title: 'candidates' });
  assert.equal(streamChip('previews').cls, 'status-previews');
  assert.deepEqual(streamChip('downloading'), { text: 'downloading…', cls: 'busy', title: 'downloading' });
  assert.deepEqual(streamChip('fetching'), { text: 'fetching…', cls: 'status-fetching', title: 'fetching' });
  assert.equal(streamChip('failed: fetch: x').cls, 'bad');
  assert.equal(streamChip('failed: fetch: x').text, 'failed: fetch: x');
  assert.deepEqual(streamChip('skipped: VOD gone'), { text: 'skipped: VOD gone', cls: 'off', title: 'skipped: VOD gone' });
  assert.deepEqual(streamChip(''), { text: '?', cls: 'busy', title: '?' });
});

test('streamBusy: working statuses, and picked only with a live run', () => {
  for (const status of ['new', 'downloading', 'transcribing', 'signals', 'fetching']) assert.equal(streamBusy({ status }), true, status);
  assert.equal(streamBusy({ status: 'picked' }), false);
  assert.equal(streamBusy({ status: 'picked', running: true }), true);
  assert.equal(streamBusy({ status: 'candidates', running: true }), false);
});

test('pollDelay polls only while a stream is busy and the screen is shown', () => {
  const idle = [{ status: 'candidates' }, { status: 'done' }];
  const busy = [{ status: 'candidates' }, { status: 'transcribing' }];
  assert.equal(pollDelay(busy, true), 10_000);
  assert.equal(pollDelay(busy, false), null);
  assert.equal(pollDelay(idle, true), null);
  assert.equal(pollDelay(idle, true, { kick: true }), 10_000);
  assert.equal(pollDelay(idle, true, { rendering: true }), 10_000);
  assert.equal(pollDelay(idle, false, { rendering: true }), null);
});

test('activitySteps marks the steps before the current one as past', () => {
  assert.deepEqual(activitySteps('fetch').map((s) => `${s.label}:${s.state}`), ['Intake:past', 'Moments:past', 'Fetch:now', 'Edit:todo', 'Preview:todo']);
  assert.ok(activitySteps('done').every((s) => s.state === 'past'));
  assert.ok(activitySteps('nonsense').every((s) => s.state === 'todo'));
});

test('activityRows: five steps, duration and what the row waits on', () => {
  const list = streamList([{ vod: '123', title: 'x', date: '2026-11-01', duration: 3725, status: 'candidates' }]);
  const rows = activityRows([row({ waiting_claude: true, step: 'moments' }), { kind: 'inbox', id: 'inbox', title: 'Inbox', step: 'edit', waiting_claude: true, error: null, retry: null, failed: [] }], list, true);
  assert.equal(rows[0]!.steps.length, 5);
  assert.equal(rows[0]!.meta, '2026-11-01 · 1:02:05');
  assert.equal(rows[0]!.wait, 'on');
  assert.equal(rows[0]!.selectable, true);
  assert.equal(rows[1]!.selectable, false);
  assert.equal(rows[1]!.meta, '');
  assert.equal(activityRows([row({ waiting_claude: true })], list, false)[0]!.wait, 'waiting');
  assert.equal(activityRows([row({ waiting_claude: true })], list, null)[0]!.wait, 'waiting');
  assert.equal(activityRows([row()], list, true)[0]!.wait, 'none');
  assert.deepEqual(activityRows('nope', list, true), []);
});

test('a skipped VOD gone row shows its sentence and no Retry', () => {
  const [r] = activityRows([row({ step: 'done', error: 'Skipped: VOD gone.', retry: null })], [], true);
  assert.equal(r!.error, 'Skipped: VOD gone.');
  assert.equal(r!.retry, null);
  // even when the engine sends a retry kind, by the row's sentence or by the stream's status
  assert.equal(activityRows([row({ error: 'Skipped: VOD gone.', retry: 'intake' })], [], true)[0]!.retry, null);
  const list = streamList([{ vod: '123', status: 'skipped: VOD gone' }]);
  assert.equal(activityRows([row({ error: 'Intake failed: x.', retry: 'intake' })], list, true)[0]!.retry, null);
});

test('a failure row shows its one sentence and Retry', () => {
  const [r] = activityRows([row({ error: 'Intake failed: no audio.', retry: 'intake' })], [], true);
  assert.equal(r!.error, 'Intake failed: no audio.');
  assert.equal(r!.retry, 'intake');
  const [p] = activityRows([row({ error: 'A preview failed: x.', retry: 'preview', failed: ['c1', 'c2'] })], [], true);
  assert.deepEqual(p!.failed, ['c1', 'c2']);
  assert.equal(activityRows([row({ retry: 'fetch' })], [], true)[0]!.retry, null, 'no error, no Retry');
});

test('parseVodInput', () => {
  assert.deepEqual(parseVodInput('123'), { id: '123' });
  assert.deepEqual(parseVodInput('  2311223344 '), { id: '2311223344' });
  assert.deepEqual(parseVodInput('https://www.twitch.tv/videos/123'), { url: 'https://www.twitch.tv/videos/123' });
  assert.deepEqual(parseVodInput('https://www.twitch.tv/videos/123?t=1h2m3s'), { url: 'https://www.twitch.tv/videos/123?t=1h2m3s' });
  assert.deepEqual(parseVodInput('twitch.tv/videos/55'), { url: 'twitch.tv/videos/55' });
  assert.deepEqual(parseVodInput('abc'), { error: "not a Twitch VOD id or URL: 'abc'" });
  assert.deepEqual(parseVodInput('https://twitch.tv/videos/abc'), { error: "not a Twitch VOD id or URL: 'https://twitch.tv/videos/abc'" });
  assert.deepEqual(parseVodInput('   '), { error: 'Paste a Twitch VOD link or number first' });
});

test('processBody: the engine takes {latest} or {vod}', () => {
  assert.deepEqual(processBody({ id: '12' }), { vod: '12' });
  assert.deepEqual(processBody({ url: 'https://www.twitch.tv/videos/12' }), { vod: 'https://www.twitch.tv/videos/12' });
  assert.deepEqual(processBody('latest'), { latest: true });
});

test('processorView: this PC, another PC, none, unnamed', () => {
  const on = processorView({ this_pc: 'home', streams: { processor: 'HOME' }, platforms: { twitch: { connected: true } } });
  assert.equal(on.checked, true);
  assert.equal(on.latestEnabled, true);
  assert.match(on.note, /^HOME \(this PC\) is the processor/);
  const other = processorView({ this_pc: 'HOME', streams: { processor: 'LAPTOP' }, platforms: {} });
  assert.equal(other.checked, false);
  assert.equal(other.latestEnabled, false);
  assert.match(other.note, /^LAPTOP is the processor, not this PC\. Switching this on makes HOME/);
  assert.match(processorView({ this_pc: 'HOME', streams: { processor: '' } }).note, /No PC processes streams automatically yet/);
  const none = processorView({ this_pc: '' });
  assert.equal(none.disabled, true);
  assert.equal(none.note, 'This PC has no name, so it cannot be the processor.');
  assert.equal(processorView(null).disabled, true);
});

test('twitchAt builds the timestamp and encodes the VOD id', () => {
  assert.equal(twitchAt('123', 3725.9), 'https://www.twitch.tv/videos/123?t=1h2m5s');
  assert.equal(twitchAt('a b/c', -4), 'https://www.twitch.tv/videos/a%20b%2Fc?t=0h0m0s');
});

const cands = [
  { id: 'c2', start: 600, end: 650, score: 1.5, signals: { audio: 3.21, words: 1 }, text: 'later' },
  { id: 'c1', start: 60, end: 125, score: 2.25, signals: { clips: 4.5 }, text: 'x'.repeat(120) },
];

test('candidateRows sorts by start and shortens the words', () => {
  const rows = candidateRows({ candidates: cands });
  assert.deepEqual(rows.map((r) => r.id), ['c1', 'c2']);
  assert.equal(rows[0]!.time, '0:01:00');
  assert.equal(rows[0]!.length, '1m 05s');
  assert.equal(rows[0]!.score, '2.25');
  assert.equal(rows[0]!.signal, 'viewer clips 4.5');
  assert.equal(rows[0]!.words.length, 111);
  assert.equal(rows[0]!.fullText.length, 120);
  assert.equal(rows[1]!.signal, 'audio 3.2');
});

const est = (low: number, high: number) => ({ low, high, vs_median: 2, confidence: 'high', why: 'w' });
test('momentRows: kept moments best TikTok estimate first, skipped apart', () => {
  const s = {
    candidates: cands,
    picks: { c1: 'picked' },
    moments: [
      { id: 'c2', keep: true, type: 'fail', reason: 'r2', hook: 'h', clip_length: 20.4, estimate: { tiktok: est(1000, 3000), youtube: est(500, 1500) } },
      { id: 'c1', keep: true, type: 'win', reason: 'r1', clip_length: 30, estimate: { tiktok: est(5000, 9000) } },
      { id: 'zz', keep: false, type: 'meh', reason: 'dull' },
    ],
  };
  const v = momentRows(s);
  assert.deepEqual(v.kept.map((m) => m.id), ['c1', 'c2']);
  assert.equal(v.kept[0]!.span, '1m 05s → 30s');
  assert.equal(v.kept[0]!.tiktok?.band, '5–9k');
  assert.equal(v.kept[0]!.youtube, null);
  assert.equal(v.kept[1]!.hook, 'h');
  assert.equal(v.kept[1]!.tiktok?.vs, '×2.0 · high');
  assert.deepEqual(v.skipped.map((m) => m.id), ['zz']);
  assert.equal(v.skipped[0]!.start, null);
  assert.equal(v.picked, 1);
});

test('detailKind picks the body the old screen showed', () => {
  assert.equal(detailKind({ status: 'candidates' }), 'candidates');
  assert.equal(detailKind({ status: 'moments', moments: [{}] }), 'moments');
  assert.equal(detailKind({ status: 'picked', moments: [{}] }), 'moments');
  assert.equal(detailKind({ status: 'fetching', moments: [{}] }), 'fetch');
  assert.equal(detailKind({ status: 'previews', moments: [{}] }), 'fetch');
  assert.equal(detailKind({ status: 'failed: fetch: x' }), 'fetch-failed');
  assert.equal(detailKind({ status: 'failed: boom' }), 'failed');
  assert.equal(detailKind({ status: 'skipped: VOD gone' }), 'skipped');
  assert.equal(detailKind({ status: 'transcribing', running: false }), 'stopped');
  assert.equal(detailKind({ status: 'transcribing', running: true }), 'busy');
  assert.equal(detailKind({ status: 'moments' }), 'other');
});

test('fetchView: states, drop and retry only on the processing PC', () => {
  const s = {
    status: 'editing', processor: 'HOME', this_pc: 'home', running: false,
    candidates: cands,
    moments: [{ id: 'c1', keep: true, reason: 'why' }],
    picks: { c1: 'picked', c2: 'picked', c3: 'skipped' },
    clips: { c1: { state: 'retry', reason: 'net' }, c2: { state: 'done', output: 'a.mp4', sound_tip: 'tip' } },
  };
  const v = fetchView(s);
  assert.equal(v.here, true);
  assert.deepEqual(v.rows.map((r) => r.id), ['c1', 'c2']);
  assert.equal(v.rows[0]!.label, 'failed, can retry');
  assert.equal(v.rows[0]!.cls, 'bad');
  assert.equal(v.rows[0]!.canDrop, true);
  assert.equal(v.rows[0]!.reason, 'net');
  assert.equal(v.rows[1]!.label, 'approved');
  assert.equal(v.rows[1]!.output, 'a.mp4');
  assert.equal(v.rows[1]!.soundTip, 'tip');
  assert.equal(v.canRetry, true);
  assert.equal(v.intro, 'editing');
  const away = fetchView({ ...s, processor: 'LAPTOP' });
  assert.equal(away.here, false);
  assert.equal(away.canRetry, false);
  assert.equal(away.rows[0]!.canDrop, false);
  const fetching = fetchView({ ...s, status: 'fetching', clips: {} });
  assert.equal(fetching.rows[0]!.label, 'waiting');
  assert.equal(fetching.intro, 'stopped-here');
  assert.equal(fetchView({ ...s, status: 'previews', clips: { c1: { state: 'preview failed: x' } } }).inReview, true);
  assert.equal(fetchView({ ...s, status: 'fetching', running: true }).intro, 'running');
});
