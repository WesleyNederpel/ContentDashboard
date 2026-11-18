import type { CreditsPayload } from '../../src/domain/snapshot.ts';
import { renderCredits } from './render.ts';
import { fallbackPayload, fetchCredits, mayShow } from './safety.ts';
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

let state: PlayerState = { phase: 'idle', runId: 0 };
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
  const speed = payload.style?.speedPxPerSec > 0 ? payload.style.speedPxPerSec : FALLBACK_SPEED;
  const duration = scrollDurationMs(column.offsetHeight, viewport, speed);
  const t0 = performance.now();
  const tick = (now: number): void => {
    column.style.transform = `translate3d(0, ${scrollOffset(now - t0, speed, viewport)}px, 0)`;
    raf = requestAnimationFrame(tick);
  };
  raf = requestAnimationFrame(tick);
  after(duration, runId);
}

async function load(runId: number): Promise<void> {
  let p = await fetchCredits(fetch, TIMINGS.fetchTimeoutMs, () => new Date());
  // A payload without a sections array is invalid; never show an error, show the fallback instead.
  if (!Array.isArray(p?.sections)) p = fallbackPayload(new Date());
  const obs = await obsStatus();
  if (!mayShow(p, obs)) p = fallbackPayload(new Date());
  if (state.runId !== runId || state.phase !== 'loading') return;
  payload = p;
  renderCredits(payload, column);
  column.style.transform = `translate3d(0, ${window.innerHeight}px, 0)`;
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
      void load(runId);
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

function connect(): void {
  let ws: WebSocket;
  try {
    ws = new WebSocket('ws://127.0.0.1:4790/live');
  } catch {
    setTimeout(connect, RECONNECT_MS);
    return;
  }
  ws.addEventListener('open', () => ws.send(JSON.stringify({ type: 'hello', role: 'overlay' })));
  ws.addEventListener('close', () => setTimeout(connect, RECONNECT_MS));
  ws.addEventListener('error', () => ws.close());
}

window.addEventListener('obsSourceActiveChanged', (e) => {
  const active = (e as CustomEvent<{ active?: boolean }>).detail?.active;
  dispatch({ type: active ? 'activate' : 'deactivate' });
});

connect();
if (new URLSearchParams(location.search).get('start') === 'load') dispatch({ type: 'activate' });
