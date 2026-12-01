import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  choiceAverages,
  csvBody,
  csvHeaders,
  ignoreBody,
  jobDone,
  learningChips,
  linkBody,
  manualBody,
  platformTiles,
  rankVideos,
  refreshLabel,
  scatterPoints,
  sumKnown,
  unlinkedRows,
} from '../../ui/screens/stats-model.ts';
import { latestByPost } from '../../ui/screens/videos-model.ts';

test('jobDone: done and failed end the job; queued and running do not', () => {
  assert.equal(jobDone({ state: 'done' }), true);
  assert.equal(jobDone({ state: 'failed' }), true);
  assert.equal(jobDone({ state: 'running' }), false);
  assert.equal(jobDone({ state: 'queued' }), false);
  assert.equal(jobDone(null), false);
  assert.equal(jobDone('nonsense'), false);
});

test('sumKnown: a sum of only unknowns stays unknown, a missing count is not 0', () => {
  assert.equal(sumKnown([{ views: null }, {}], 'views'), null);
  assert.equal(sumKnown([{ views: 5 }, { views: null }, { views: 7 }], 'views'), 12);
  assert.equal(sumKnown([], 'views'), null);
});

const links = {
  a: { youtube: { id: 'y1' }, tiktok: { id: 't1' } },
  b: { youtube: { id: 'y2' } },
  _ignored: { tiktok: { id: 'ign' } },
  _no_auto: { youtube: { id: 'no' } },
};
const rows = [
  { platform: 'youtube', post_id: 'y1', views: 100, likes: 4, fetched_at: '2026-12-01T10:00:00Z' },
  { platform: 'youtube', post_id: 'y2', views: null, likes: null, fetched_at: '2026-12-01T10:00:00Z' },
  { platform: 'youtube', post_id: 'no', views: 999, fetched_at: '2026-12-01T10:00:00Z' },
  { platform: 'tiktok', post_id: 't1', views: 30, likes: 2, fetched_at: '2026-12-01T10:00:00Z' },
  { platform: 'tiktok', post_id: 'ign', views: 500, fetched_at: '2026-12-01T10:00:00Z' },
];

test('platformTiles: only linked posts count; _ignored and _no_auto are not videos', () => {
  const t = platformTiles(latestByPost(rows), links);
  const yt = t.find((x) => x.platform === 'youtube')!;
  assert.deepEqual([yt.label, yt.views, yt.likes, yt.posts], ['YOUTUBE', 100, 4, 2]);
  const tt = t.find((x) => x.platform === 'tiktok')!;
  assert.deepEqual([tt.views, tt.posts], [30, 1]);
  assert.equal(t.find((x) => x.platform === 'instagram')!.views, null);
});

const videos = [
  { name: 'a', duration: 20, type: 'clip', features: { tease: true, flashback: false, sfx: 2, hook_color: 'red', type: 'clip' } },
  { name: 'b', duration: 30, features: { tease: false, flashback: true, sfx: 0, hook_color: 'red', type: 'announcement' } },
  { name: 'c', duration: 10 },
  { name: 'd', duration: 5, features: { sfx: 4 } },
];
const lk = { ...links, d: { youtube: { id: 'y3' } } };
const rk = rankVideos(videos, latestByPost([...rows, { platform: 'youtube', post_id: 'y3', views: 7, fetched_at: '2026-12-01T10:00:00Z' }]), lk);

test('rankVideos: only videos with a link, most views first, unknown totals last', () => {
  assert.deepEqual(rk.map((r) => [r.name, r.total]), [['a', 130], ['d', 7], ['b', null]]);
  assert.equal(rk[0]!.vs.tiktok!.views, 30);
});

test('scatterPoints: videos with a plan and known views only', () => {
  assert.deepEqual(scatterPoints(rk), [{ x: 20, y: 130, name: 'a' }, { x: 5, y: 7, name: 'd' }]);
});

test('choiceAverages: groups with their size, empty groups 0, hook colours added', () => {
  const avg = choiceAverages(rk);
  const get = (l: string) => avg.find((a) => a.label === l);
  assert.deepEqual(get('tease (1)'), { label: 'tease (1)', value: 130 });
  assert.deepEqual(get('no tease (1)'), { label: 'no tease (1)', value: 7 }); // d has a plan without tease: counts as "no tease"
  assert.equal(get('flashback (0)')!.value, 0);
  assert.equal(get('3+ SFX (1)')!.value, 7);
  assert.equal(get('hook red (1)')!.value, 130);
});

test('learningChips: never and late are marked', () => {
  assert.deepEqual(learningChips({ daily: '2026-11-30', week: null, daily_late: false, week_late: true }), [
    { text: 'Daily learning 2026-11-30', late: false },
    { text: 'Playbook rewritten never', late: true },
  ]);
  assert.equal(learningChips(undefined).length, 2);
});

test('refreshLabel: the newest ok refresh, or no stats yet', () => {
  assert.equal(refreshLabel({}), 'no stats yet');
  assert.equal(refreshLabel({ tiktok: { ok: true, at: '2026-12-01T10:00:00Z' }, youtube: { ok: false, at: '2026-12-02T10:00:00Z' } }).startsWith('stats '), true);
});

test('unlinkedRows: label cut at 60, date cut at 10, suggestion as a percentage', () => {
  const [r] = unlinkedRows([{ platform: 'tiktok', post_id: 'p1', caption: 'x'.repeat(80), url: 'https://t/1', posted_at: '2026-12-01T09:00:00Z', views: 3, suggestion: { video: 'a', score: 0.876 } }]);
  assert.equal(r!.label.length, 60);
  assert.equal(r!.posted, '2026-12-01');
  assert.deepEqual(r!.suggestion, { video: 'a', percent: 88 });
  assert.equal(r!.key, 'tiktok:p1');
  const [n] = unlinkedRows([{ platform: 'youtube', post_id: 'p2' }]);
  assert.equal(n!.label, 'p2');
  assert.equal(n!.suggestion, null);
});

test('request bodies follow the engine handlers', () => {
  const [r] = unlinkedRows([{ platform: 'tiktok', post_id: 'p1', url: 'https://t/1' }]);
  assert.deepEqual(linkBody('a', r!), { video: 'a', platform: 'tiktok', post_id: 'p1', url: 'https://t/1' });
  assert.deepEqual(ignoreBody(r!), { platform: 'tiktok', post_id: 'p1' });
  assert.deepEqual(manualBody({ platform: 'tiktok', url: ' https://t/1 ', views: '5', likes: '', comments: '', shares: '', posted_at: '' }), {
    platform: 'tiktok', url: 'https://t/1', views: '5', likes: '', comments: '', shares: '', posted_at: '',
  });
});

test('csvHeaders: separator from the first line, quotes stripped; csvBody keeps only chosen columns', () => {
  assert.deepEqual(csvHeaders('"Video link";Views;Likes\r\nx;1;2'), ['Video link', 'Views', 'Likes']);
  assert.deepEqual(csvHeaders('a\tb\n1\t2'), ['a', 'b']);
  assert.deepEqual(csvHeaders('a,b,c'), ['a', 'b', 'c']);
  assert.deepEqual(csvBody('tiktok', { url: 'Video link', views: 'Views', likes: '' }, 'TEXT'), { platform: 'tiktok', mapping: { url: 'Video link', views: 'Views' }, text: 'TEXT' });
});
