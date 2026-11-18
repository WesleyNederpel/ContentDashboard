import type { CreditsPayload } from '../../src/domain/snapshot.ts';
import { renderCredits } from './render.ts';
import { decidePlay, fallbackPayload, loadCredits, previewAllowed, safeSpeed } from './safety.ts';
import { next, TIMINGS, type PlayerInput, type PlayerState } from './player.ts';
import { scrollDurationMs, scrollOffset } from './scroll.ts';

const FALLBACK_SPEED = 55;
const RECONNECT_MS = 5000;

interface ObsStudio {
  getStatus?: (cb: (status: { streaming?: boolean }) => void) => void;
}
const obsstudio = (window as unknown as { obsstudio?: ObsStudio }).obsstudio;

const stage = document.getElementById('stage') as HTMLElement;
const column = document.getElementById('column') as HTMLElement;

// Preview mode (panel iframe) only exists outside OBS: with window.obsstudio present preview=1 is ignored.
const preview = previewAllowed(location.search, 'obsstudio' in window);

let state: PlayerState = { phase: 'idle', runId: 0, test: false };
let sourceActive = false;
let pendingPreview: CreditsPayload | null = null;
let timer: ReturnType<typeof setTimeout> | undefined;
let raf = 0;
let payload: CreditsPayload = fallbackPayload(new Date());

function obsStatus(): Promise<{ streaming: boolean } | null> {
  const get = obsstudio?.getStatus;
  if (!get) return Promise.resolve(null);
  return new Promise((resolve) => {
    const t = setTimeout(() => resolve(null), 1000);
    try {
      get.call(obsstudio, (s) => {
        clearTimeout(t);
        resolve(typeof s?.streaming === 'boolean' ? { streaming: s.streaming } : null);
      });
    } catch {
      clearTimeout(t);
      resolve(null);
    }
  });
}

function setFade(ms: number, opacity: number): void {
  stage.style.transition = `opacity ${ms}ms linear`;
  stage.style.opacity = String(opacity);
}

function stopScrolling(): void {
  cancelAnimationFrame(raf);
  raf = 0;
}

function after(ms: number, runId: number): void {
  clearTimeout(timer);
  timer = setTimeout(() => dispatch({ type: 'phaseDone', runId }), ms);
}

function startScrolling(runId: number): void {
  const viewport = window.innerHeight;
  const speed = safeSpeed(payload.style?.speedPxPerSec, FALLBACK_SPEED);
  const duration = scrollDurationMs(column.offsetHeight, viewport, speed);
  const t0 = performance.now();
  const tick = (now: number): void => {
    column.style.transform = `translate3d(0, ${scrollOffset(now - t0, speed, viewport)}px, 0)`;
    raf = requestAnimationFrame(tick);
  };
  raf = requestAnimationFrame(tick);
  after(duration, runId);
}

/** Same shape check a fetched payload gets: a usable payload has a sections array. */
function validPreview(data: unknown): data is CreditsPayload {
  return typeof data === 'object' && data !== null && Array.isArray((data as Partial<CreditsPayload>).sections);
}

async function load(runId: number): Promise<void> {
  let p: CreditsPayload;
  if (preview) {
    // Preview mode never fetches and never talks to OBS: it shows exactly what the panel posted.
    p = pendingPreview ?? fallbackPayload(new Date());
  } else {
    p = await loadCredits(fetch, obsStatus, TIMINGS.fetchTimeoutMs, () => new Date(), state.test ? '/api/credits?test=1' : '/api/credits');
  }
  if (state.runId !== runId || state.phase !== 'loading') return;
  try {
    try {
      renderCredits(p, column);
      payload = p;
    } catch {
      // Malformed contents (e.g. rows is not an array): never show an error, show the fallback.
      payload = fallbackPayload(new Date());
      renderCredits(payload, column);
    }
    column.style.transform = `translate3d(0, ${window.innerHeight}px, 0)`;
  } catch {
    dispatch({ type: 'deactivate' });
    return;
  }
  dispatch({ type: 'loaded', runId });
}

function dispatch(input: PlayerInput): void {
  const prev = state;
  state = next(state, input);
  if (state.phase === prev.phase && state.runId === prev.runId) return;
  const { runId } = state;
  switch (state.phase) {
    case 'loading':
      clearTimeout(timer);
      stopScrolling();
      setFade(0, 0);
      load(runId).catch(() => dispatch({ type: 'deactivate' }));
      break;
    case 'fadingIn':
      setFade(TIMINGS.fadeInMs, 1);
      after(TIMINGS.fadeInMs, runId);
      break;
    case 'scrolling':
      startScrolling(runId);
      break;
    case 'fadingOut':
      stopScrolling();
      setFade(TIMINGS.fadeOutMs, 0);
      after(TIMINGS.fadeOutMs, runId);
      break;
    case 'stopping':
      stopScrolling();
      setFade(TIMINGS.stopMs, 0);
      after(TIMINGS.stopMs, runId);
      break;
    case 'idle':
      clearTimeout(timer);
      stopScrolling();
      setFade(0, 0);
      column.replaceChildren();
      break;
  }
}

function onSocketMessage(ws: WebSocket, raw: unknown): void {
  let msg: { type?: unknown; id?: unknown; test?: unknown };
  try {
    msg = JSON.parse(String(raw));
  } catch {
    return;
  }
  if (msg?.type !== 'play' || msg.test !== true || typeof msg.id !== 'string') return;
  const id = msg.id;
  obsStatus()
    .then((obs) => {
      const decision = decidePlay(sourceActive, obs);
      ws.send(JSON.stringify(decision.ok ? { type: 'playResult', id, ok: true } : { type: 'playResult', id, ok: false, reason: decision.reason }));
      if (decision.ok) dispatch({ type: 'activate', test: true });
    })
    .catch(() => {});
}

function connect(): void {
  let ws: WebSocket;
  try {
    ws = new WebSocket('ws://127.0.0.1:4790/live');
  } catch {
    setTimeout(connect, RECONNECT_MS);
    return;
  }
  ws.addEventListener('open', () => ws.send(JSON.stringify({ type: 'hello', role: 'overlay' })));
  ws.addEventListener('message', (e) => onSocketMessage(ws, e.data));
  ws.addEventListener('close', () => setTimeout(connect, RECONNECT_MS));
  ws.addEventListener('error', () => ws.close());
}

if (preview) {
  // Only the panel (same origin) may drive the preview; OBS events and the socket are not used.
  window.addEventListener('message', (e) => {
    if (e.origin !== location.origin) return;
    const data = e.data as { type?: unknown; payload?: unknown } | null;
    if (data?.type !== 'previewPlay' || !validPreview(data.payload)) return;
    pendingPreview = data.payload;
    dispatch({ type: 'deactivate' });
    // A new run replaces whatever the preview was showing; a stale one is stopped first.
    dispatch({ type: 'activate' });
  });
} else {
  window.addEventListener('obsSourceActiveChanged', (e) => {
    const active = (e as CustomEvent<{ active?: boolean }>).detail?.active;
    sourceActive = !!active;
    dispatch({ type: active ? 'activate' : 'deactivate' });
  });
  connect();
  if (new URLSearchParams(location.search).get('start') === 'load') dispatch({ type: 'activate' });
}
