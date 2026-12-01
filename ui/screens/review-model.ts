import type { EngineStatusLike } from '../engine-labels.ts';

export type ReviewAction = 'approve' | 'feedback' | 'reject' | 'pick' | 'retry';
export type Side = 'a' | 'b';

type RawSide = { v: number; file: string | null; pc?: string | null; note?: string; cut_plan?: string } | null;
type RawPair = {
  round: number;
  pending: string[];
  failed: string[];
  failed_why?: Record<string, string>;
  a?: RawSide;
  b?: RawSide;
};

/** One item of `GET /api/review`, as the clip engine sends it. */
export type RawReviewItem = {
  kind: 'stream' | 'inbox';
  vod?: string;
  cid?: string;
  name?: string;
  title?: string;
  state?: string | null;
  version?: number | null;
  file?: string | null;
  pc?: string | null;
  cut_plan?: string;
  long?: boolean;
  trial_views?: number | null;
  trial_result?: 'winner' | 'loser' | null;
  trial_bar?: number | null;
  pair?: RawPair | null;
};

export type ReviewItem = {
  /** Stable per card: `stream/<vod>/<cid>` or `inbox/<name>`. */
  key: string;
  /** `pair` while an A/B round is open; `single` otherwise (and again after a pick). */
  kind: 'single' | 'pair';
  source: 'stream' | 'inbox';
  title: string;
  state: string;
  version: number | null;
  file: string | null;
  pc: string;
  cutPlan: string;
  long: boolean;
  trialViews: number | null;
  trialResult: 'winner' | 'loser' | null;
  trialBar: number | null;
  pair: RawPair | null;
  raw: RawReviewItem;
  actionPath(action: ReviewAction): string;
};

const enc = encodeURIComponent;

export function actionPath(item: Pick<ReviewItem, 'source' | 'raw'>, action: ReviewAction): string {
  const r = item.raw;
  return item.source === 'stream'
    ? `/api/streams/${enc(String(r.vod ?? ''))}/clips/${enc(String(r.cid ?? ''))}/${action}`
    : `/api/inbox-clips/${enc(String(r.name ?? ''))}/${action}`;
}

export function reviewItems(data: unknown): ReviewItem[] {
  if (!Array.isArray(data)) return [];
  const items: ReviewItem[] = [];
  for (const entry of data) {
    if (!entry || typeof entry !== 'object') continue;
    const r = entry as RawReviewItem;
    const source = r.kind === 'stream' ? 'stream' : 'inbox';
    items.push({
      key: source === 'stream' ? `stream/${r.vod}/${r.cid}` : `inbox/${r.name}`,
      kind: r.pair ? 'pair' : 'single',
      source,
      title: String(r.title ?? r.name ?? ''),
      state: String(r.state ?? ''),
      version: r.version ?? null,
      file: r.file || null,
      pc: String(r.pc ?? ''),
      cutPlan: String(r.cut_plan ?? ''),
      long: !!r.long,
      trialViews: r.trial_views ?? null,
      trialResult: r.trial_result ?? null,
      trialBar: r.trial_bar ?? null,
      pair: r.pair ?? null,
      raw: r,
      actionPath: (action) => actionPath({ source, raw: r }, action),
    });
  }
  return items;
}

export const previewName = (file: string | null | undefined): string => String(file ?? '').replace(/-v\d+\.mp4$/, '');

export const failedText = (state: string): string =>
  `The preview failed: ${state.replace(/^preview failed:\s*/, '').replace(/\.\s*$/, '') || 'unknown error'}.`;

export const isFailed = (state: string): boolean => state.startsWith('preview failed');

/** The meta line under a single card's title. */
export function metaLine(item: ReviewItem): string {
  const kind = item.source === 'stream' ? 'stream clip' : item.long ? 'Long video' : 'inbox';
  const trial =
    item.trialResult === 'loser'
      ? ` · Trial Reel: ${item.trialViews ?? '?'} views (under ${item.trialBar ?? 500})`
      : item.trialViews != null
        ? ` · did well as a Trial Reel: ${item.trialViews} views`
        : '';
  return `${item.version ? `v${item.version}` : 'first version'} · ${kind}${trial}`;
}

export type SideStatus = { kind: 'none' | 'rendering' | 'failed' | 'again' | 'missing'; text: string };
export type SideView = {
  side: Side;
  label: string;
  v: number | null;
  file: string | null;
  note: string;
  cutPlan: string | null;
  /** Set when the version exists but its file is on another PC. */
  elsewhere: string | null;
  status: SideStatus;
  /** Which button the side shows: Pick (+ feedback), a plain Approve (the working side of a failed pair), Retry. */
  button: 'pick' | 'approve' | 'retry' | 'none';
};
export type PairView = { state: string; failed: boolean; canPick: boolean; round: number; sides: SideView[] };

/** An A/B pair: Pick only while both exist and nothing renders or failed; a failed side gets Retry. */
export function pairState(item: ReviewItem): PairView | null {
  const p = item.pair;
  if (!p) return null;
  const st = item.state;
  const failed = isFailed(st);
  const canPick = st === 'preview' && !!p.a && !!p.b && !p.pending.length && !p.failed.length;
  const sides = (['a', 'b'] as const).map((side): SideView => {
    const s = p[side] ?? null;
    const L = side.toUpperCase();
    const why = String((p.failed_why ?? {})[side] ?? 'render failed').replace(/\.\s*$/, '');
    let status: SideStatus;
    let button: SideView['button'] = 'none';
    if (p.pending.includes(side)) status = { kind: 'rendering', text: `${L} is rendering.` };
    else if (failed && p.failed.includes(side)) {
      status = { kind: 'failed', text: `${L} failed: ${why}.` };
      button = 'retry';
    } else if (p.failed.includes(side)) status = { kind: 'again', text: `${L} is being made again.` };
    else if (!s) status = { kind: 'missing', text: `No ${L} yet.` };
    else status = { kind: 'none', text: '' };
    if (button === 'none') {
      const lone = failed && !p.pending.length && !!s?.file && !p.failed.includes(side);
      if (canPick && s?.file) button = 'pick';
      else if (lone) button = 'approve';
    }
    return {
      side,
      label: L,
      v: s?.v ?? null,
      file: s?.file || null,
      note: s?.note ?? '',
      cutPlan: s ? (s.cut_plan ?? '') : null,
      elsewhere: s && !s.file ? `v${s.v} is on ${s.pc || 'another PC'}.` : null,
      status,
      button,
    };
  });
  return { state: st, failed, canPick, round: p.round, sides };
}

/** The confirm dialog's paragraphs for an Approve or Pick (plain text; the screen builds the nodes). */
export function approveText(
  item: Pick<ReviewItem, 'title' | 'long' | 'source'>,
  version: number | string | null,
  file: string | null | undefined,
): string[] {
  const name = previewName(file);
  const head = `Approve v${version} of ${item.title}?`;
  if (item.long) {
    return [
      head,
      `The preview is moved as it is to OneDrive\\ClipEditor Long\\${name}.mp4 (no second render, not in the posting queue) and its other versions are deleted. Its downloaded stream footage goes to the Recycle Bin.`,
    ];
  }
  const who = item.source === 'stream' ? 'Its inbox fragment goes' : 'Its source files in inbox/ go';
  return [head, `The preview is moved as it is to output/${name}.mp4 (no second render) and its other versions are deleted. ${who} to the Recycle Bin.`];
}

export type PostCaption = { caption?: string; own: string[]; head?: string; warnings: string[] };

/** The caption the posting queue will use: the cut plan's POST lines (render.py --dry). */
export function postCaption(cutPlan: string | null | undefined): PostCaption | null {
  const lines = String(cutPlan ?? '').split(/\r?\n/);
  const cap = lines.find((l) => l.startsWith('POST  caption: '));
  const own = lines.filter((l) => /^POST {2}(tiktok|youtube|instagram) caption: /.test(l)).map((l) => l.slice(6));
  const head = lines.find((l) => l.startsWith('POST  title: ') || l.startsWith('POST  game: '));
  const warnings = lines.filter((l) => l.startsWith('WARNING: post:')).map((l) => l.replace('WARNING: post: ', ''));
  if (!cap && !head && !warnings.length) return null;
  return { ...(cap ? { caption: cap.slice(15) } : {}), own, ...(head ? { head: head.slice(6) } : {}), warnings };
}

/** One request per card at a time: its buttons are disabled while a request is on its way. */
export function reviewActionState(pending: ReadonlySet<string>, key: string): { disabled: boolean } {
  return { disabled: pending.has(key) };
}

/** What the screen says instead of the cards while the clip engine is not running; null when it runs. */
export function reviewEngineMessage(engines: EngineStatusLike[], opts: { inSettings?: boolean } = {}): string | null {
  const clip = engines.find((e) => e.name === 'clip');
  if (clip?.state === 'running') return null;
  if (clip?.state === 'starting') return 'The clip engine is starting.';
  const why = clip?.reason?.trim();
  if (why === 'not configured') {
    return `No ClipEditor folder is set on this PC. Choose it ${opts.inSettings ? 'under This PC below' : 'in Settings → This PC'}.`;
  }
  if (!why) return 'The clip engine is not running.';
  const sentence = why.charAt(0).toUpperCase() + why.slice(1);
  return `The clip engine is not running. ${/[.!?]$/.test(sentence) ? sentence : `${sentence}.`}`;
}

/** When a card must be rebuilt: only when its item changed. A pending action does not count (it would unload the live video). */
export const cardSignature = (item: ReviewItem): string => JSON.stringify(item.raw);

/** One request per card key at a time. */
export function createPendingGuard(): { begin(key: string): boolean; end(key: string): void; keys: ReadonlySet<string> } {
  const keys = new Set<string>();
  return {
    begin: (key) => (keys.has(key) ? false : (keys.add(key), true)),
    end: (key) => void keys.delete(key),
    keys,
  };
}

/** What the shared feedback box of a pair sends. */
export type FbMode = 'a' | 'b' | 'both';
export const FB_MODE: Record<FbMode, [button: string, placeholder: string]> = {
  a: ['Pick A and send feedback', 'What should change in A?'],
  b: ['Pick B and send feedback', 'What should change in B?'],
  both: ['Send feedback on both', 'What should change in both?'],
};
