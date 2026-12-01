// What the Activity screen shows, as plain data: the screen turns it into nodes. Old code: engines/clip/dashboard/app.js (streams).

export type Obj = Record<string, unknown>;
export const obj = (v: unknown): Obj => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : {});
export const arr = (v: unknown): Obj[] => (Array.isArray(v) ? v.map(obj) : []);
export const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));
const fin = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const enc = encodeURIComponent;

export const STREAM_POLL_MS = 10_000;
/** After a start the detached run needs a moment before it writes its first status: keep polling this long. */
export const STREAM_KICK_MS = 120_000;
const STREAM_BUSY = ['new', 'downloading', 'transcribing', 'signals', 'fetching'];

// ---------------------------------------------------------------- time and links
export function hms(t: unknown): string {
  const n = Math.max(0, Math.floor(Number(t) || 0));
  return `${Math.floor(n / 3600)}:${String(Math.floor((n % 3600) / 60)).padStart(2, '0')}:${String(n % 60).padStart(2, '0')}`;
}

export function spanText(sec: number): string {
  const s = Math.max(0, Math.round(sec));
  return s >= 60 ? `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s` : `${s}s`;
}

export function twitchAt(vod: string, t: number): string {
  const n = Math.max(0, Math.floor(t));
  return `https://www.twitch.tv/videos/${enc(vod)}?t=${Math.floor(n / 3600)}h${Math.floor((n % 3600) / 60)}m${n % 60}s`;
}

/** A link from the engine's data is only ever followed when it is http(s). */
export const safeUrl = (u: unknown): string => (/^https?:\/\//i.test(str(u)) ? str(u) : '');

// ---------------------------------------------------------------- streams and the list
export type StreamItem = { vod: string; title: string; date: string; duration: number; status: string; warnings: string[]; candidates: number; running: boolean };

export function streamList(data: unknown): StreamItem[] {
  return arr(data)
    .filter((s) => s.vod !== undefined)
    .map((s) => ({
      vod: str(s.vod),
      title: str(s.title),
      date: str(s.date),
      duration: Number(s.duration) || 0,
      status: str(s.status),
      warnings: Array.isArray(s.warnings) ? s.warnings.map(str) : [],
      candidates: typeof s.candidates === 'number' ? s.candidates : 0,
      running: s.running === true,
    }));
}

/** A run is (or should be) going: poll these. `picked` with a live run: the fetch is starting. */
export const streamBusy = (s: { status?: string; running?: boolean }): boolean =>
  STREAM_BUSY.includes(str(s.status)) || (s.status === 'picked' && s.running === true);

export type Chip = { text: string; cls: string; title: string };

export function streamChip(status: string | undefined): Chip {
  const st = status || '?';
  const cls = ['candidates', 'moments', 'picked', 'fetching', 'editing', 'previews', 'done'].includes(st)
    ? `status-${st}`
    : st.startsWith('failed')
      ? 'bad'
      : st.startsWith('skipped')
        ? 'off'
        : 'busy';
  return { text: streamBusy({ status: st }) ? `${st}…` : st, cls, title: st };
}

/** Milliseconds until the next stream poll; null = stop (nothing is running, or the screen is not shown). */
export function pollDelay(list: { status?: string; running?: boolean }[], onScreen: boolean, extra: { kick?: boolean; rendering?: boolean } = {}): number | null {
  if (!onScreen) return null;
  return list.some(streamBusy) || extra.kick || extra.rendering ? STREAM_POLL_MS : null;
}

// ---------------------------------------------------------------- the Activity list
export const STEPS = [
  ['intake', 'Intake'],
  ['moments', 'Moments'],
  ['fetch', 'Fetch'],
  ['edit', 'Edit'],
  ['preview', 'Preview'],
] as const;
export type StepView = { id: string; label: string; state: 'past' | 'now' | 'todo' };

export function activitySteps(step: string): StepView[] {
  const at = step === 'done' ? STEPS.length : STEPS.findIndex(([id]) => id === step);
  return STEPS.map(([id, label], n) => ({ id, label, state: n < at ? 'past' : n === at ? 'now' : 'todo' }));
}

export type RetryKind = 'fetch' | 'intake' | 'preview';
export type ActivityRow = {
  key: string;
  kind: 'stream' | 'inbox';
  id: string;
  title: string;
  /** Date and length of a stream; empty for the inbox. */
  meta: string;
  steps: StepView[];
  /** Whether Claude is on it, or the row waits for a session; `none` when it waits on nothing. */
  wait: 'none' | 'on' | 'waiting';
  error: string | null;
  /** Only a failed row can be retried; a skipped one (VOD gone) cannot. */
  retry: RetryKind | null;
  failed: string[];
  selectable: boolean;
};

export function activityRows(data: unknown, streams: StreamItem[], claude: boolean | null): ActivityRow[] {
  const info = new Map(streams.map((s) => [s.vod, s]));
  return arr(data).map((r) => {
    const kind = r.kind === 'stream' ? 'stream' : 'inbox';
    const id = str(r.id);
    const s = kind === 'stream' ? info.get(id) : undefined;
    const error = str(r.error) || null;
    // A skipped stream (VOD gone) is final: no Retry, whatever the engine sent.
    const skipped = s?.status.startsWith('skipped') || error?.startsWith('Skipped:');
    const retry = error && !skipped && (r.retry === 'fetch' || r.retry === 'intake' || r.retry === 'preview') ? r.retry : null;
    return {
      key: `${kind}/${id}`,
      kind,
      id,
      title: str(r.title) || id,
      meta: s ? `${s.date}${s.duration ? ` · ${hms(s.duration)}` : ''}` : '',
      steps: activitySteps(str(r.step)),
      wait: r.waiting_claude !== true ? 'none' : claude === true ? 'on' : 'waiting',
      error,
      retry,
      failed: Array.isArray(r.failed) ? r.failed.map(str) : [],
      selectable: kind === 'stream',
    };
  });
}

// ---------------------------------------------------------------- the controls
export type ProcessorView = { checked: boolean; disabled: boolean; note: string; latestEnabled: boolean };

/** The processor switch and its note, from GET /api/settings. */
export function processorView(settings: unknown): ProcessorView {
  const s = obj(settings);
  const me = str(s.this_pc).toUpperCase();
  const proc = str(obj(s.streams).processor).trim().toUpperCase();
  const on = !!proc && proc === me;
  const note = !me
    ? 'This PC has no name, so it cannot be the processor.'
    : on
      ? `${me} (this PC) is the processor: it looks for new streams every hour and processes them. Streams from before you switched this on are left alone.`
      : proc
        ? `${proc} is the processor, not this PC. Switching this on makes ${me} the processor instead.`
        : `No PC processes streams automatically yet. Switch this on to make ${me} (this PC) the processor.`;
  return { checked: on, disabled: !me, note, latestEnabled: !!obj(obj(s.platforms).twitch).connected };
}

export const twitchConnected = (settings: unknown): boolean => processorView(settings).latestEnabled;

const ID_RE = /^\d+$/;
const URL_RE = /(?:^|\/\/)(?:[\w-]+\.)?twitch\.tv\/videos\/(\d+)(?=$|[/?#])/i; // the engine's own rule (vod.py)

/** What the paste box holds: a VOD number, a twitch.tv/videos link, or why not (the engine's wording). */
export function parseVodInput(text: string): { id: string } | { url: string } | { error: string } {
  const s = text.trim();
  if (!s) return { error: 'Paste a Twitch VOD link or number first' };
  if (ID_RE.test(s)) return { id: s };
  if (URL_RE.test(s)) return { url: s };
  return { error: `not a Twitch VOD id or URL: '${s}'` };
}

/** The body of POST /api/streams/process: the newest VOD, or `vod` (the engine takes an id or a link there). */
export function processBody(what: 'latest' | { id: string } | { url: string }): { latest: true } | { vod: string } {
  if (what === 'latest') return { latest: true };
  return { vod: 'id' in what ? what.id : what.url };
}

// ---------------------------------------------------------------- the open stream
export type DetailKind = 'candidates' | 'moments' | 'fetch' | 'fetch-failed' | 'failed' | 'skipped' | 'stopped' | 'busy' | 'other';

export function detailKind(s: Obj): DetailKind {
  const status = str(s.status);
  const hasMoments = arr(s.moments).length > 0;
  if (status === 'candidates') return 'candidates';
  if ((status === 'moments' || status === 'picked') && hasMoments) return 'moments';
  if (['fetching', 'editing', 'previews', 'done'].includes(status) && hasMoments) return 'fetch';
  if (status.startsWith('failed: fetch')) return 'fetch-failed';
  if (status.startsWith('failed')) return 'failed';
  if (status.startsWith('skipped')) return 'skipped';
  if (streamBusy({ status })) return s.running === false ? 'stopped' : 'busy';
  return 'other';
}

/** The fetch, like the intake, runs on the PC that processed the stream (or any PC when none is recorded). */
export const fetchHere = (s: Obj): boolean => {
  const proc = str(s.processor).trim();
  return !proc || proc.toUpperCase() === str(s.this_pc).toUpperCase();
};

/** Resume is offered only when nobody else can be running the stream: its processor is this PC (or unknown). */
export const resumeHere = fetchHere;

const SIGNAL_NAMES: Record<string, string> = { clips: 'viewer clips', audio: 'audio', words: 'words' };
function strongest(sig: unknown): string {
  const top = Object.entries(obj(sig))
    .filter((e): e is [string, number] => typeof e[1] === 'number' && Number.isFinite(e[1]))
    .sort((a, b) => b[1] - a[1])[0];
  return top ? `${SIGNAL_NAMES[top[0]] ?? top[0]} ${top[1].toFixed(1)}` : '–';
}

export type Cand = { id: string; start: number; end: number };
export const candidates = (s: Obj): (Obj & Cand)[] =>
  arr(s.candidates)
    .map((c) => ({ ...c, id: str(c.id), start: Number(c.start) || 0, end: Number(c.end) || 0 }))
    .sort((a, b) => a.start - b.start);

export type CandidateRow = { id: string; start: number; end: number; time: string; length: string; score: string; signal: string; words: string; fullText: string };

export function candidateRows(s: Obj): CandidateRow[] {
  return candidates(s).map((k) => {
    const text = str(k.text);
    return {
      id: k.id,
      start: k.start,
      end: k.end,
      time: hms(k.start),
      length: spanText(k.end - k.start),
      score: Number(k.score).toFixed(2),
      signal: strongest(k.signals),
      words: text.length > 110 ? `${text.slice(0, 110)}…` : text,
      fullText: text,
    };
  });
}

// ---- approval ①: Claude's verdicts as a list
const compactK = (n: number): string => (n >= 1000 ? `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k` : String(Math.round(n)));

function bandText(e: Obj): string {
  const low = fin(e.low);
  const high = fin(e.high);
  if (low === null || high === null) return '–';
  const lo = compactK(low);
  const hi = compactK(high);
  return `${lo.endsWith('k') && hi.endsWith('k') ? lo.slice(0, -1) : lo}–${hi}`;
}

export type EstimateView = { band: string; vs: string; why: string };
const estimateView = (e: unknown): EstimateView | null => {
  if (!e || typeof e !== 'object') return null;
  const o = obj(e);
  const vs = fin(o.vs_median);
  return { band: bandText(o), vs: `×${vs === null ? '?' : vs.toFixed(1)} · ${str(o.confidence) || '?'}`, why: str(o.why) };
};

export type MomentRow = {
  id: string;
  /** Start in the stream; null when the verdict names no candidate. */
  start: number | null;
  time: string;
  span: string;
  type: string;
  reason: string;
  hook: string;
  tiktok: EstimateView | null;
  youtube: EstimateView | null;
  text: string;
};

const middle = (m: Obj): number => {
  const t = obj(obj(m.estimate).tiktok);
  const lo = fin(t.low);
  const hi = fin(t.high);
  return lo !== null && hi !== null ? (lo + hi) / 2 : -1;
};

export function momentRows(s: Obj): { kept: MomentRow[]; skipped: MomentRow[]; picked: number } {
  const byId = new Map(candidates(s).map((c) => [c.id, c]));
  const toRow = (m: Obj): MomentRow => {
    const c = byId.get(str(m.id));
    const len = fin(m.clip_length);
    return {
      id: str(m.id),
      start: c ? c.start : null,
      time: c ? hms(c.start) : '–',
      span: `${c ? spanText(c.end - c.start) : '?'} → ${len === null ? '?' : `${Math.round(len)}s`}`,
      type: str(m.type),
      reason: str(m.reason),
      hook: str(m.hook),
      tiktok: estimateView(obj(m.estimate).tiktok),
      youtube: estimateView(obj(m.estimate).youtube),
      text: c ? str(c.text) : '',
    };
  };
  const moments = arr(s.moments);
  const kept = moments.filter((m) => m.keep).sort((a, b) => middle(b) - middle(a) || (Number(a.rank) || 0) - (Number(b.rank) || 0));
  return {
    kept: kept.map(toRow),
    skipped: moments.filter((m) => !m.keep).map(toRow),
    picked: Object.values(obj(s.picks)).filter((v) => v === 'picked').length,
  };
}

// ---- fetch: the picked moments become video spans
const CLIP_STATE: Record<string, string> = {
  fetched: 'downloaded',
  retry: 'failed, can retry',
  rendering: 'rendering',
  preview: 'preview ready',
  feedback: 'feedback sent',
  done: 'approved',
  rejected: 'rejected',
  trial: 'Trial Reel on Instagram',
  'trial ended': 'trial ended',
};
const clipLabel = (st: string): string | null => CLIP_STATE[st] ?? (st.startsWith('preview failed') ? 'preview failed' : null);
const clipChip = (st: string): string =>
  st === 'retry' || st.startsWith('preview failed')
    ? 'bad'
    : st === 'rejected' || st === 'trial ended'
      ? 'off'
      : st === 'done'
        ? 'status-done'
        : st === 'fetched'
          ? 'status-picked'
          : st === 'preview' || st === 'feedback' || st === 'trial'
            ? 'status-review'
            : 'busy';

export type FetchRow = { id: string; time: string; label: string; cls: string; state: string; rendering: boolean; reason: string; output: string; soundTip: string; canDrop: boolean };
export type FetchIntro = 'running' | 'stopped-here' | 'stopped-elsewhere' | 'editing' | 'previews' | 'done';
export type FetchView = { here: boolean; intro: FetchIntro; rows: FetchRow[]; inReview: boolean; canRetry: boolean };

export function fetchView(s: Obj): FetchView {
  const byId = new Map(candidates(s).map((c) => [c.id, c]));
  const verdict = new Map(arr(s.moments).map((m) => [str(m.id), m]));
  const clips = obj(s.clips);
  const status = str(s.status);
  const here = fetchHere(s);
  const ids = Object.entries(obj(s.picks))
    .filter(([, v]) => v === 'picked')
    .map(([id]) => id)
    .sort((a, b) => (byId.get(a)?.start ?? 0) - (byId.get(b)?.start ?? 0));
  const state = (id: string): string => str(obj(clips[id]).state);
  const rows = ids.map((id): FetchRow => {
    const c = byId.get(id);
    const clip = obj(clips[id]);
    const st = state(id);
    return {
      id,
      time: c ? hms(c.start) : '–',
      label: clipLabel(st) ?? (status === 'fetching' ? 'waiting' : 'not fetched'),
      cls: clipChip(st),
      state: st,
      rendering: st === 'rendering',
      reason: str(clip.reason) || str(verdict.get(id)?.reason),
      output: st === 'done' ? str(clip.output) : '',
      soundTip: str(clip.sound_tip),
      canDrop: st === 'retry' && here && status !== 'fetching',
    };
  });
  const intro: FetchIntro =
    status === 'fetching' ? (s.running === true ? 'running' : here ? 'stopped-here' : 'stopped-elsewhere') : status === 'editing' ? 'editing' : status === 'previews' ? 'previews' : 'done';
  return {
    here,
    intro,
    rows,
    inReview: ids.some((id) => ['rendering', 'preview', 'feedback'].includes(state(id)) || state(id).startsWith('preview failed')),
    canRetry: ids.some((id) => state(id) === 'retry') && here && status !== 'fetching' && status !== 'done',
  };
}

/** The toast after Fetch now / Retry / Resume: the engine answers `started`, `busy` or `waits for <PC>`. */
export function fetchToast(answer: unknown): { text: string; error: boolean } {
  const a = str(answer);
  if (a === 'started') return { text: 'Fetching started', error: false };
  if (a.startsWith('waits for')) return { text: `Fetching ${a}: it starts there`, error: true };
  return { text: 'A fetch of this stream is already running', error: true };
}
