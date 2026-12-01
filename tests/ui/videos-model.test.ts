import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  approveDayBody,
  batchPanel,
  batchToast,
  dayView,
  filterVideos,
  fmt,
  growthSeries,
  latestByPost,
  queueEditBody,
  queueExplain,
  queueRowActions,
  queueRows,
  videoCard,
  videoStats,
  videoStatus,
} from '../../ui/screens/videos-model.ts';

const links = { clip1: { youtube: { id: 'y1', url: 'https://youtu.be/y1' }, tiktok: { id: 't1', url: 'javascript:alert(1)', auto: true } } };

test('videoStatus: posted only when linked and approved', () => {
  assert.equal(videoStatus({ name: 'clip1', status: 'approved' }, links), 'posted');
  assert.equal(videoStatus({ name: 'clip2', status: 'approved' }, links), 'approved');
  assert.equal(videoStatus({ name: 'clip1', status: 'review' }, links), 'review');
  assert.equal(videoStatus({ name: 'clip1' }, links), 'review');
  assert.equal(videoStatus({ name: 'x', status: '' }, {}), 'review');
  assert.equal(videoStatus({ name: 'x', status: 'approved' }, undefined), 'approved');
});

test('fmt: a missing count is a dash, big numbers compact', () => {
  assert.equal(fmt(null), '–');
  assert.equal(fmt(undefined), '–');
  assert.equal(fmt(1234), '1,234');
  assert.equal(fmt(12500), '12.5K');
});

const rows = [
  { platform: 'youtube', post_id: 'y1', views: 10, fetched_at: '2026-12-01T10:00:00Z', posted_at: '2026-12-01T09:00:00Z', likes: 1, url: 'https://youtu.be/y1' },
  { platform: 'youtube', post_id: 'y1', views: 50, fetched_at: '2026-12-01T19:00:00Z', posted_at: '2026-12-01T09:00:00Z', likes: 2 },
  { platform: 'youtube', post_id: 'y1', views: 90, fetched_at: '2026-12-10T09:00:00Z', posted_at: '2026-12-01T09:00:00Z' },
  { platform: 'tiktok', post_id: 't1', views: null, fetched_at: '2026-12-01T10:00:00Z' },
  { platform: 'tiktok', post_id: 't1', views: 5, fetched_at: '2026-12-01T11:00:00Z' },
];

test('latestByPost keeps the newest row per post; videoStats falls back to the link url', () => {
  const latest = latestByPost(rows);
  assert.equal(latest.get('youtube:y1')?.views, 90);
  const vs = videoStats('clip1', links, latest);
  assert.equal(vs.youtube?.views, 90);
  assert.equal(vs.tiktok?.views, 5);
  assert.deepEqual(videoStats('clip1', links, new Map()).youtube, { url: 'https://youtu.be/y1' });
  assert.deepEqual(videoStats('none', links, latest), {});
});

test('growthSeries: hours since posted, unknown views skipped, cut at maxHours', () => {
  const s = growthSeries({ rows, links }, 'clip1', 168);
  const yt = s.find((x) => x.platform === 'youtube')!;
  assert.deepEqual(yt.points, [{ x: 1, y: 10 }, { x: 10, y: 50 }]); // 9 days is past 168 h
  const tt = s.find((x) => x.platform === 'tiktok')!;
  assert.deepEqual(tt.points, [{ x: 0, y: 5 }]); // the null-views row is not the start
  assert.equal(growthSeries({ rows, links }, 'clip1', 400).find((x) => x.platform === 'youtube')!.points.length, 3);
  assert.deepEqual(growthSeries({ rows, links }, 'unknown'), []);
  assert.deepEqual(growthSeries({ rows: [], links }, 'clip1'), []);
});

test('videoCard and filterVideos', () => {
  const v = { name: 'My clip', date: '2026-12-01', type: 'clip', status: 'approved', hook: 'Big Hook', duration: 21.46, warning: null };
  const card = videoCard(v, { rows, links: { 'My clip': { youtube: { id: 'y1' } } } }, latestByPost(rows));
  assert.equal(card.status, 'posted');
  assert.equal(card.duration, '21.5s');
  assert.deepEqual(card.chips, [{ platform: 'youtube', text: 'YT 90' }]);
  assert.equal(card.warning, '');
  assert.equal(videoCard({ ...v, duration: null }, { rows: [], links: {} }, new Map()).duration, '');
  assert.deepEqual(videoCard(v, { rows: [], links: {} }, new Map()).chips, []);
  assert.equal(filterVideos([v, { ...v, name: 'other', hook: 'x' }], 'BIG').length, 1);
  assert.equal(filterVideos([v], '').length, 1);
});

test('queueExplain: browser posting, and the slot count words', () => {
  assert.match(
    queueExplain({ slots: ['10:00', '19:00'], browser_posting: { on: true } }),
    /^Every morning Claude lists today's clips in chat .* \(10:00, 19:00, Dutch time\)\. A clip you leave out moves to the next day's list\.$/,
  );
  assert.equal(
    queueExplain({ slots: ['10:00', '19:00'] }),
    'Two a day around 10:00, 19:00 (Dutch time, up to 20 minutes either way). YouTube uploads private; TikTok arrives as a draft in your inbox;',
  );
  assert.match(queueExplain({ slots: [] }), /^No a day around /);
  assert.match(queueExplain({ slots: ['1', '2', '3', '4', '5', '6', '7'] }), /^7 a day around /);
});

test('batchPanel: off, on with a pause, and the leftovers of the last switch-on', () => {
  const off = batchPanel({}, [], []);
  assert.equal(off.on, false);
  assert.equal(off.note, 'off');
  assert.deepEqual(off.rows, []);
  const on = batchPanel({ on: true, slots: ['12:00', '20:00'], next: '12:00', left: 3, ends: '2026-12-05', paused: 'no caption' }, ['a', 'b'], ['c']);
  assert.equal(on.on, true);
  assert.equal(on.note, 'only Trial Reels go to Instagram, at 12:00, 20:00 (Dutch time); other videos post YouTube and TikTok at their slot, their Instagram waits until the batch is off');
  assert.deepEqual(on.rows.map((r) => r.kind), ['next', 'paused', 'skipped', 'held']);
  assert.equal(on.rows[0]!.text, 'Next slot: 12:00 · 3 left, ends 2026-12-05');
  assert.equal(on.rows[1]!.text, 'no caption');
  assert.equal(on.rows[2]!.text, 'No caption in their note, not added: a, b');
  assert.equal(on.rows[3]!.text, 'Added, but held until you fix the caption (Edit): c');
  assert.equal(batchPanel({ on: true }, [], []).rows[0]!.text, 'Next slot: - · 0 left');
  assert.match(batchPanel({ on: true }, [], []).note, /at -/);
});

test('batchToast', () => {
  assert.equal(batchToast({ added: ['a', 'b'] }), 'Trial Reel batch on: 2 older video(s) added');
  assert.equal(batchToast({ added: [], needs_caption: ['c'], skipped: ['d', 'e'] }), 'Trial Reel batch on: 0 older video(s) added, 1 held (check caption), 2 skipped (no caption)');
  assert.equal(batchToast({}), 'Trial Reel batch on: 0 older video(s) added');
});

const entry = (over: Record<string, unknown> = {}) => ({
  name: 'clip1', when: 'Today 19:05', caption: 'Dikke clutch #wesleynederpel', check_caption: false, captions: { tiktok: 'tt cap' },
  youtube: { state: 'queued' }, tiktok: { state: 'queued' }, instagram: { state: 'queued' }, batch: false, wait: '', wait_text: '', ...over,
});

test('queueRowActions: queued = edit + remove; Instagram still waiting = edit only; failed = retry per platform', () => {
  assert.deepEqual(queueRowActions(entry()), { copy: true, edit: true, remove: true, retry: [] });
  assert.deepEqual(queueRowActions(entry({ youtube: { state: 'live' } })), { copy: true, edit: true, remove: false, retry: [] });
  assert.deepEqual(queueRowActions(entry({ youtube: { state: 'live' }, instagram: { state: 'live' } })), { copy: true, edit: false, remove: false, retry: [] });
  assert.deepEqual(queueRowActions(entry({ tiktok: { state: 'failed', error: 'x' } })), { copy: true, edit: true, remove: false, retry: [{ platform: 'tiktok', label: 'Retry TT' }] });
  // an announcement's Trial Reel is a part of its own
  const ann = entry({ instagram_trial: { state: 'failed', error: 'no' } });
  assert.deepEqual(queueRowActions(ann).retry, [{ platform: 'instagram_trial', label: 'Retry IG trial' }]);
  assert.equal(queueRowActions(entry({ instagram_trial: { state: 'live' } })).remove, false);
  assert.equal(queueRowActions(entry({ instagram_trial: { state: 'queued' } })).remove, true);
});

test('queueRows: chips, titles, errors, Instagram held by the batch', () => {
  const q = { entries: [entry({ youtube: { state: 'live', url: 'https://youtu.be/y1' }, tiktok: { state: 'failed', error: 'boom' }, wait_text: 'failed: boom', instagram: { state: 'queued' } })] };
  const [r] = queueRows(q, { on: true });
  assert.equal(r!.title, 'Today 19:05');
  assert.equal(r!.waitChip?.bad, true);
  assert.deepEqual(r!.errors, ['TT: boom']);
  assert.deepEqual(r!.ownCaptions, ['TT: tt cap']);
  const [yt, tt, ig] = r!.chips;
  assert.equal(yt!.text, 'YT live');
  assert.equal(yt!.cls, 'status-done');
  assert.equal(yt!.href, 'https://youtu.be/y1');
  assert.equal(tt!.cls, 'bad');
  assert.equal(tt!.title, 'boom');
  assert.equal(ig!.text, 'IG waits for the Trial Reel batch');
  assert.equal(queueRows({ entries: [entry({ batch: true })] }, { on: true })[0]!.chips[2]!.text, 'IG queued'); // a batch video is not held
  assert.equal(queueRows({ entries: [entry({ when: null, batch: true })] }, {})[0]!.title, 'Trial Reel batch');
  assert.equal(queueRows({ entries: [entry({ when: null })] }, {})[0]!.title, '-');
});

test('queueRows: a javascript: url gets no link; Instagram notes', () => {
  const live = entry({ youtube: { state: 'live', url: 'javascript:alert(1)' }, instagram: { state: 'live', trial: true, trial_ok: false }, tiktok: { state: 'waiting_tap' } });
  const [r] = queueRows({ entries: [live] }, {});
  assert.equal(r!.chips[0]!.href, undefined);
  assert.equal(r!.chips[1]!.text, 'TT draft in your TikTok inbox');
  assert.deepEqual(r!.chips[2]!.extra, { text: 'normal Reel!', cls: 'bad' });
  const ok = queueRows({ entries: [entry({ instagram: { state: 'skipped', trial: true, reason: 'posted as a Trial Reel' } })] }, {})[0]!.chips[2]!;
  assert.deepEqual(ok.extra, { text: 'Trial Reel', cls: 'off' });
  assert.equal(ok.text, 'IG not posted');
  assert.equal(ok.title, 'posted as a Trial Reel');
});

test('queueRows: odd characters stay data', () => {
  const [r] = queueRows({ entries: [entry({ name: `a"b'<script>😀`, caption: '<b>x</b>' })] }, {});
  assert.equal(r!.name, `a"b'<script>😀`);
  assert.equal(r!.caption, '<b>x</b>');
});

test('queueEditBody: trimmed, one caption per platform', () => {
  assert.deepEqual(
    queueEditBody('clip1', { caption: ' c ', captions: { tiktok: ' t ', youtube: '', instagram: ' i' }, title: ' T ', game: ' G ' }),
    { name: 'clip1', caption: 'c', captions: { tiktok: 't', youtube: '', instagram: 'i' }, title: 'T', game: 'G' },
  );
});

test('dayView: who can still be approved; approveDayBody sends date + names', () => {
  const d = dayView({
    date: '2026-12-01', n: 2, why: 'a stream day', left_out: [{ name: 'z', reason: 'caption flagged' }], approved: ['a'],
    clips: [{ name: 'a', slot: '10:07', platforms: ['tiktok', 'youtube'], caption: 'ca' }, { name: 'b', slot: null, platforms: ['youtube'], caption: 'cb' }],
    due: [['a', ['tiktok']]],
  })!;
  assert.equal(d.date, '2026-12-01');
  assert.equal(d.clips[0]!.approved, true);
  assert.equal(d.clips[0]!.slot, '10:07');
  assert.equal(d.clips[1]!.slot, 'next day');
  assert.equal(d.clips[0]!.platforms, 'TikTok, YouTube');
  assert.deepEqual(d.pending, ['b']);
  assert.deepEqual(d.leftOut, ['z: caption flagged']);
  assert.deepEqual(d.due, ['a: TikTok']);
  assert.equal(dayView(null), null);
  assert.equal(dayView({ date: 'x' })!.clips.length, 0);
  assert.deepEqual(approveDayBody('2026-12-01', ['b']), { date: '2026-12-01', names: ['b'] });
});
