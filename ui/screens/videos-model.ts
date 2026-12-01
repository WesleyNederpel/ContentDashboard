// What the Videos & Posting screen shows, as plain data: the screen turns it into nodes. Old code: engines/clip/dashboard/app.js (videos, posting queue).
import { safeUrl } from '../url.ts';
import { arr, obj, str, type Obj } from './activity-model.ts';

export const VIDEOS_POLL_MS = 15_000;

export const PLATFORMS = ['tiktok', 'instagram', 'youtube'] as const;
export const SHORT: Record<string, string> = { tiktok: 'TT', instagram: 'IG', youtube: 'YT', instagram_trial: 'IG trial' };
export const NAMES: Record<string, string> = { tiktok: 'TikTok', instagram: 'Instagram', youtube: 'YouTube', twitch: 'Twitch' };
export const CAPTION_PLATFORMS = ['tiktok', 'youtube', 'instagram'] as const;

export type Video = { name: string; date?: string; type?: string; status?: string; hook?: string; duration?: number | null; warning?: string | null };
export type Links = Record<string, Record<string, Obj>>;
export type StatsData = { rows: Obj[]; links: Links };

/** `GET /api/stats` as the screens use it: rows and links only. */
export function statsData(data: unknown): StatsData {
  const d = obj(data);
  return { rows: arr(d.rows), links: obj(d.links) as Links };
}

export const fmt = (n: number | null | undefined): string =>
  n == null ? '–' : new Intl.NumberFormat('en', { notation: n >= 10000 ? 'compact' : 'standard', maximumFractionDigits: 1 }).format(n);

// ---------------------------------------------------------------- stats helpers
const postKey = (r: Obj): string => `${str(r.platform)}:${str(r.post_id)}`;

/** The newest row of every post. */
export function latestByPost(rows: Obj[]): Map<string, Obj> {
  const latest = new Map<string, Obj>();
  for (const r of rows) {
    const k = postKey(r);
    const old = latest.get(k);
    if (!old || str(r.fetched_at) >= str(old.fetched_at)) latest.set(k, r);
  }
  return latest;
}

/** Per platform the video's latest numbers (or just its link when no snapshot exists yet). */
export function videoStats(name: string, links: Links | undefined, latest: Map<string, Obj>): Record<string, Obj> {
  const mine = obj(links?.[name]);
  const out: Record<string, Obj> = {};
  for (const p of PLATFORMS) {
    const l = obj(mine[p]);
    if (mine[p]) out[p] = latest.get(`${p}:${str(l.id)}`) ?? { url: l.url };
  }
  return out;
}

export function videoStatus(v: Pick<Video, 'name' | 'status'>, links: Links | undefined): string {
  return Object.keys(obj(links?.[v.name])).length && v.status === 'approved' ? 'posted' : v.status || 'review';
}

export type SeriesPoint = { x: number; y: number };
export type Series = { platform: string; points: SeriesPoint[] };

/** Views per platform against hours since posted, up to `maxHours`; rows without a views count are unknown, not 0. */
export function growthSeries(stats: StatsData, name: string, maxHours = 168): Series[] {
  const mine = obj(stats.links[name]);
  const out: Series[] = [];
  for (const p of PLATFORMS) {
    if (!mine[p]) continue;
    const id = str(obj(mine[p]).id);
    const rows = stats.rows.filter((r) => r.platform === p && r.post_id === id && r.views != null);
    if (!rows.length) continue;
    const start = Date.parse(str(rows[0]!.posted_at || rows[0]!.fetched_at));
    const points = rows
      .map((r) => ({ x: (Date.parse(str(r.fetched_at)) - start) / 3.6e6, y: Number(r.views) }))
      .filter((pt) => pt.x <= maxHours);
    out.push({ platform: p, points });
  }
  return out;
}

// ---------------------------------------------------------------- the grid
export type VideoCard = { name: string; date: string; type: string; status: string; duration: string; chips: { platform: string; text: string }[]; warning: string };

export function videoCard(v: Video, stats: StatsData, latest: Map<string, Obj>): VideoCard {
  const vs = videoStats(v.name, stats.links, latest);
  return {
    name: v.name,
    date: str(v.date),
    type: str(v.type),
    status: videoStatus(v, stats.links),
    duration: v.duration ? `${v.duration.toFixed(1)}s` : '',
    chips: PLATFORMS.filter((p) => vs[p]).map((p) => ({ platform: p, text: `${SHORT[p]} ${fmt(vs[p]!.views as number | null | undefined)}` })),
    warning: str(v.warning),
  };
}

export function filterVideos(videos: Video[], q: string): Video[] {
  const needle = q.toLowerCase();
  return videos.filter((v) => !needle || `${v.name} ${v.hook ?? ''}`.toLowerCase().includes(needle));
}

/** `GET /api/videos`: entries with a name only. */
export function videoList(data: unknown): Video[] {
  return arr(data).filter((v) => typeof v.name === 'string' && v.name) as unknown as Video[];
}

// ---------------------------------------------------------------- posting queue
const POST_STATE: Record<string, Record<string, string>> = {
  youtube: { queued: 'queued', uploading: 'uploading', waiting_tap: 'private: set it public', live: 'live', failed: 'failed', scheduled: 'scheduled in Chrome', browser_due: 'Chrome posts it at its slot' },
  tiktok: { queued: 'queued', uploading: 'uploading', waiting_tap: 'draft in your TikTok inbox', live: 'live', failed: 'failed', scheduled: 'scheduled in Chrome', browser_due: 'Chrome posts it at its slot' },
  instagram: { queued: 'queued', uploading: 'uploading', live: 'live', failed: 'failed', skipped: 'not posted' },
  instagram_trial: { queued: 'queued', uploading: 'uploading', live: 'live', failed: 'failed', skipped: 'not posted' },
};
const POST_PLATFORMS = ['youtube', 'tiktok', 'instagram'];
// postqueue._parts: the platforms, plus an announcement's Trial Reel (instagram_trial) when the entry has one
const postParts = (e: Obj): string[] => POST_PLATFORMS.concat('instagram_trial' in e ? ['instagram_trial'] : []);
const stateOf = (e: Obj, p: string): string => str(obj(e[p]).state) || 'queued';
const allQueued = (e: Obj): boolean => postParts(e).every((p) => ['queued', 'skipped'].includes(stateOf(e, p)));
const editable = (e: Obj): boolean => allQueued(e) || stateOf(e, 'instagram') === 'queued'; // postqueue.edit's rule: Instagram (public) still waits

const COUNT_WORD = ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six'];
/** How YouTube and TikTok go out, per posting mode (QUEUE_RULES follows it). */
export function queueExplain(q: { slots: string[]; browser_posting?: { on?: boolean } | null }): string {
  const times = q.slots.join(', ');
  if (q.browser_posting?.on)
    return `Every morning Claude lists today's clips in chat (enough a day to empty the queue before the next stream) and waits for your OK; then it schedules TikTok and YouTube in Chrome at today's times (${times}, Dutch time). A clip you leave out moves to the next day's list.`;
  return `${COUNT_WORD[q.slots.length] || q.slots.length} a day around ${times} (Dutch time, up to 20 minutes either way). YouTube uploads private; TikTok arrives as a draft in your inbox;`;
}

export const QUEUE_RULES =
  "Instagram posts it as a Trial Reel (an announcement as a normal Reel), unless the Trial Reel batch is on (then it waits until the batch is off); a GTA 6 clip's Trial Reel already went out while it was in Review, so it gets TikTok and YouTube only; Instagram posts are at least 2 hours apart.";

export type BatchRow = { kind: 'next' | 'paused' | 'skipped' | 'held'; text: string };
export type BatchView = { on: boolean; note: string; rows: BatchRow[] };

export function batchPanel(tb: Obj = {}, skipped: string[] = [], needsCaption: string[] = []): BatchView {
  const on = !!tb.on;
  const slotList = Array.isArray(tb.slots) ? tb.slots.map(str) : [];
  const slots = slotList.length ? slotList.join(', ') : '-';
  const rows: BatchRow[] = [];
  if (on) {
    rows.push({ kind: 'next', text: `Next slot: ${str(tb.next) || '-'} · ${Number(tb.left ?? 0)} left${tb.ends ? `, ends ${str(tb.ends)}` : ''}` });
    if (tb.paused) rows.push({ kind: 'paused', text: str(tb.paused) });
  }
  if (skipped.length) rows.push({ kind: 'skipped', text: `No caption in their note, not added: ${skipped.join(', ')}` });
  if (needsCaption.length) rows.push({ kind: 'held', text: `Added, but held until you fix the caption (Edit): ${needsCaption.join(', ')}` });
  return {
    on,
    note: on ? `only Trial Reels go to Instagram, at ${slots} (Dutch time); other videos post YouTube and TikTok at their slot, their Instagram waits until the batch is off` : 'off',
    rows,
  };
}

/** The toast after "batch on" (the answer of POST /api/queue/trial-batch). */
export function batchToast(r: Obj): string {
  const held = names(r.needs_caption).length;
  const skipped = names(r.skipped).length;
  const added = names(r.added).length;
  return `Trial Reel batch on: ${added} older video(s) added${held ? `, ${held} held (check caption)` : ''}${skipped ? `, ${skipped} skipped (no caption)` : ''}`;
}

export const names = (v: unknown): string[] => (Array.isArray(v) ? v.map(str) : []);

export type ChipView = { text: string; cls: string; title?: string; href?: string; extra?: { text: string; cls: string } };
export type QueueRow = {
  name: string;
  title: string;
  caption: string;
  checkCaption: boolean;
  ownCaptions: string[];
  errors: string[];
  wait: string;
  waitChip: { text: string; bad: boolean } | null;
  chips: ChipView[];
  actions: RowActions;
};
export type RowActions = { copy: boolean; edit: boolean; remove: boolean; retry: { platform: string; label: string }[] };

export function queueRowActions(e: Obj): RowActions {
  const retry = postParts(e)
    .filter((p) => stateOf(e, p) === 'failed')
    .map((p) => ({ platform: p, label: `Retry ${SHORT[p] || p}` }));
  return { copy: true, edit: editable(e), remove: allQueued(e), retry };
}

function postChip(p: string, e: Obj, igHeld: boolean): ChipView {
  const st = obj(e[p]);
  const s = str(st.state) || 'queued';
  const cls = s === 'failed' ? 'bad' : s === 'live' ? 'status-done' : s === 'queued' || s === 'skipped' ? 'off' : 'busy';
  const held = igHeld && p === 'instagram' && s === 'queued'; // only Instagram waits for the batch; YouTube/TikTok never do
  const chip: ChipView = { text: `${SHORT[p] || p} ${held ? 'waits for the Trial Reel batch' : POST_STATE[p]?.[s] || s}`, cls };
  const why = str(st.error) || str(st.reason); // a failure, or why Instagram was skipped (e.g. posted as a Trial Reel)
  if (why) chip.title = why;
  if (s === 'live' && safeUrl(st.url)) chip.href = safeUrl(st.url);
  if (p === 'instagram' && st.trial) chip.extra = st.trial_ok === false ? { text: 'normal Reel!', cls: 'bad' } : { text: 'Trial Reel', cls: 'off' };
  return chip;
}

export function queueRows(q: { entries?: unknown }, tb: Obj = {}): QueueRow[] {
  return arr(q.entries).map((e) => {
    const failed = postParts(e).filter((p) => stateOf(e, p) === 'failed');
    const waitText = str(e.wait_text);
    return {
      name: str(e.name),
      title: str(e.when) || (e.batch ? 'Trial Reel batch' : '-'),
      caption: str(e.caption),
      checkCaption: !!e.check_caption,
      ownCaptions: Object.entries(obj(e.captions)).map(([p, c]) => `${SHORT[p] || p}: ${str(c)}`),
      errors: failed.map((p) => `${SHORT[p] || p}: ${str(obj(e[p]).error)}`),
      wait: str(e.wait),
      waitChip: waitText ? { text: waitText, bad: waitText.startsWith('failed') } : null,
      chips: postParts(e).map((p) => postChip(p, e, p === 'instagram' && !!tb.on && !e.batch)),
      actions: queueRowActions(e),
    };
  });
}

/** The body of POST /api/queue/edit (postqueue.edit: fields are trimmed here; an empty caption = the shared one). */
export function queueEditBody(
  name: string,
  v: { caption: string; captions: Record<string, string>; title: string; game: string },
): Obj {
  return {
    name,
    caption: v.caption.trim(),
    captions: Object.fromEntries(CAPTION_PLATFORMS.map((p) => [p, (v.captions[p] ?? '').trim()])),
    title: v.title.trim(),
    game: v.game.trim(),
  };
}

// ---------------------------------------------------------------- the morning list (GET /api/posting/day)
export type DayClip = { name: string; slot: string; platforms: string; caption: string; approved: boolean };
export type DayView = { date: string; n: number | null; why: string; clips: DayClip[]; pending: string[]; leftOut: string[]; due: string[] };

export function dayView(data: unknown): DayView | null {
  if (!data || typeof data !== 'object') return null;
  const d = obj(data);
  const approved = new Set(names(d.approved));
  const clips = arr(d.clips).map((c) => ({
    name: str(c.name),
    slot: str(c.slot) || 'next day', // a carried clip has no slot of today
    platforms: names(c.platforms).map((p) => NAMES[p] || p).join(', '),
    caption: str(c.caption),
    approved: approved.has(str(c.name)),
  }));
  return {
    date: str(d.date),
    n: typeof d.n === 'number' ? d.n : null,
    why: str(d.why),
    clips,
    pending: clips.filter((c) => !c.approved).map((c) => c.name),
    leftOut: arr(d.left_out).map((l) => `${str(l.name)}: ${str(l.reason)}`),
    due: (Array.isArray(d.due) ? d.due : []).map((x) => `${str((x as unknown[])[0])}: ${names((x as unknown[])[1]).map((p) => NAMES[p] || p).join(', ')}`),
  };
}

export const approveDayBody = (date: string, clips: string[]): { date: string; names: string[] } => ({ date, names: clips });
