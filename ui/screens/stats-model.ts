// What the Stats screen shows, as plain data: the screen turns it into nodes. Old code: engines/clip/dashboard/app.js (stats tab).
// latestByPost, videoStats, growthSeries and statsData live in videos-model.ts (the Videos screen uses them too).
import { arr, obj, str, type Obj } from './activity-model.ts';
import { NAMES, PLATFORMS, videoStats, type Links } from './videos-model.ts';

export const STATS_POLL_MS = 30_000;
export const JOB_POLL_MS = 2_000;
export const CSV_FIELDS = ['url', 'post_id', 'caption', 'posted_at', 'views', 'likes', 'comments', 'shares', 'saves'] as const;

/** A refresh job (`GET /api/jobs/<id>`) is over once it is done or failed; queued and running go on. */
export const jobDone = (job: unknown): boolean => ['done', 'failed'].includes(str(obj(job).state));

/** A missing count is unknown, not 0: a sum of only unknowns is null. */
export function sumKnown(rows: Obj[], key: string): number | null {
  const known = rows.filter((r) => r[key] != null);
  return known.length ? known.reduce((a, r) => a + Number(r[key]), 0) : null;
}

export type Tile = { platform: string; label: string; views: number | null; likes: number | null; posts: number };

/** Per platform the totals of the posts that are linked to a video (`_ignored` and `_no_auto` are bookkeeping, not videos). */
export function platformTiles(latest: Map<string, Obj>, links: Links): Tile[] {
  const linked = new Set<string>();
  for (const [name, posts] of Object.entries(links)) {
    if (name === '_ignored' || name === '_no_auto') continue;
    for (const [p, l] of Object.entries(obj(posts))) linked.add(`${p}:${str(obj(l).id)}`);
  }
  return PLATFORMS.map((p) => {
    const rows = [...latest.values()].filter((r) => r.platform === p && linked.has(`${p}:${str(r.post_id)}`));
    return { platform: p, label: NAMES[p]!.toUpperCase(), views: sumKnown(rows, 'views'), likes: sumKnown(rows, 'likes'), posts: rows.length };
  });
}

export type Ranked = { name: string; video: Obj; vs: Record<string, Obj>; total: number | null };

/** The videos with at least one linked post, most views first; a video whose views are all unknown goes last. */
export function rankVideos(videos: Obj[], latest: Map<string, Obj>, links: Links): Ranked[] {
  return videos
    .map((video) => {
      const vs = videoStats(str(video.name), links, latest);
      return { name: str(video.name), video, vs, total: sumKnown(Object.values(vs), 'views') };
    })
    .filter((o) => Object.keys(o.vs).length)
    .sort((a, b) => (b.total ?? -1) - (a.total ?? -1));
}

// Unknown views would pull the averages to 0, so only videos with a plan and a known total count.
const withPlan = (ranked: Ranked[]): (Ranked & { total: number; f: Obj })[] =>
  ranked.filter((o) => o.video.features && o.total != null).map((o) => ({ ...o, total: o.total!, f: obj(o.video.features) }));

export function scatterPoints(ranked: Ranked[]): { x: number | null; y: number; name: string }[] {
  return withPlan(ranked).map((o) => ({ x: typeof o.video.duration === 'number' ? o.video.duration : null, y: o.total, name: o.name }));
}

export function choiceAverages(ranked: Ranked[]): { label: string; value: number }[] {
  const plans = withPlan(ranked);
  const sfx = (f: Obj): number => Number(f.sfx);
  const groups: [string, (f: Obj) => boolean][] = [
    ['tease', (f) => !!f.tease],
    ['no tease', (f) => !f.tease],
    ['flashback', (f) => !!f.flashback],
    ['no flashback', (f) => !f.flashback],
    ['0 SFX', (f) => sfx(f) === 0],
    ['1-2 SFX', (f) => sfx(f) >= 1 && sfx(f) <= 2],
    ['3+ SFX', (f) => sfx(f) >= 3],
    ['clip', (f) => f.type !== 'announcement'],
    ['announcement', (f) => f.type === 'announcement'],
  ];
  for (const c of new Set(plans.map((o) => str(o.f.hook_color)).filter(Boolean))) groups.push([`hook ${c}`, (f) => f.hook_color === c]);
  return groups.map(([label, test]) => {
    const g = plans.filter((o) => test(o.f));
    return { label: `${label} (${g.length})`, value: g.length ? g.reduce((a, o) => a + o.total, 0) / g.length : 0 };
  });
}

/** `learning` of GET /api/stats: when the daily learning and the weekly playbook rewrite last ran; late ones are marked. */
export function learningChips(learning: unknown): { text: string; late: boolean }[] {
  const l = obj(learning);
  return [
    ['Daily learning', l.daily, l.daily_late],
    ['Playbook rewritten', l.week, l.week_late],
  ].map(([t, d, late]) => ({ text: `${t as string} ${d ? str(d) : 'never'}`, late: !!late }));
}

/** The line beside Refresh: when a platform last refreshed fine (`refresh` of GET /api/settings). */
export function refreshLabel(refresh: unknown): string {
  const r = obj(refresh);
  const times = PLATFORMS.map((p) => (obj(r[p]).ok ? str(obj(r[p]).at) : '')).filter(Boolean).sort();
  const last = times.at(-1);
  if (!last || Number.isNaN(Date.parse(last))) return 'no stats yet';
  return `stats ${new Date(last).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' })}`;
}

/** A platform whose login needs renewing (`reconnect`), with the engine's reason. */
export function reconnectNotes(refresh: unknown): string[] {
  const r = obj(refresh);
  return PLATFORMS.filter((p) => obj(r[p]).reconnect).map((p) => `${NAMES[p]}: ${str(obj(r[p]).error)}. Reconnect it in Settings.`);
}

export type UnlinkedRow = {
  key: string;
  platform: string;
  postId: string;
  url: string;
  label: string;
  posted: string;
  views: number | null;
  suggestion: { video: string; percent: number } | null;
};

/** `GET /api/unlinked`. */
export function unlinkedRows(data: unknown): UnlinkedRow[] {
  return arr(data).map((r) => {
    const s = obj(r.suggestion);
    const postId = str(r.post_id);
    return {
      key: `${str(r.platform)}:${postId}`,
      platform: str(r.platform),
      postId,
      url: str(r.url),
      label: (str(r.caption) || postId).slice(0, 60),
      posted: str(r.posted_at).slice(0, 10),
      views: typeof r.views === 'number' ? r.views : null,
      suggestion: s.video ? { video: str(s.video), percent: Math.round(Number(s.score) * 100) } : null,
    };
  });
}

// ---------------------------------------------------------------- request bodies (checked against dashboard.py)
/** POST /api/link: video, platform and post_id are needed; the url is kept with the link. */
export const linkBody = (video: string, r: Pick<UnlinkedRow, 'platform' | 'postId' | 'url'>): Obj => ({ video, platform: r.platform, post_id: r.postId, url: r.url });
/** POST /api/ignore. */
export const ignoreBody = (r: Pick<UnlinkedRow, 'platform' | 'postId'>): Obj => ({ platform: r.platform, post_id: r.postId });

export type ManualForm = { platform: string; url: string; views: string; likes: string; comments: string; shares: string; posted_at: string };
/** POST /api/manual: a platform and a link (the engine uses it as the post id); counts go as typed ("1,234" and "12K" are fine, empty = unknown). */
export const manualBody = (f: ManualForm): ManualForm => ({
  platform: f.platform,
  url: f.url.trim(),
  views: f.views.trim(),
  likes: f.likes.trim(),
  comments: f.comments.trim(),
  shares: f.shares.trim(),
  posted_at: f.posted_at.trim(),
});

/** The header cells of a CSV's first line; the separator is the first of `;` tab `,` that the line contains. */
export function csvHeaders(text: string): string[] {
  const first = text.split(/\r?\n/)[0] ?? '';
  const sep = [';', '\t', ','].find((d) => first.includes(d)) ?? ',';
  return first.split(sep).map((h) => h.replace(/^"|"$/g, '').trim());
}

/** POST /api/csv: our field -> the CSV's header, only for the fields that were mapped. */
export function csvBody(platform: string, mapping: Record<string, string>, text: string): Obj {
  return { platform, mapping: Object.fromEntries(Object.entries(mapping).filter(([, h]) => h)), text };
}
