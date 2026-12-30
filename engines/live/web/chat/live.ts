import type { ViewNode } from './render.ts';

const RECONNECT_MS = 5000;

/** Turns a view node into an element; text only ever goes in as textContent. */
export function buildNode(n: ViewNode): HTMLElement {
  const el = document.createElement(n.tag);
  if (n.className) el.className = n.className;
  if (n.text !== undefined) el.textContent = n.text;
  if (n.attrs) for (const [k, v] of Object.entries(n.attrs)) el.setAttribute(k, v);
  if (n.style) for (const [k, v] of Object.entries(n.style)) el.style.setProperty(k, v);
  if (n.children) for (const c of n.children) el.appendChild(buildNode(c));
  return el;
}

/** Connects to /live as `role` and keeps reconnecting. `onFrame` gets every parsed frame. */
export function connectLive(role: 'chat' | 'stream', onFrame: (frame: unknown) => void): void {
  const again = (): void => void setTimeout(() => connectLive(role, onFrame), RECONNECT_MS);
  let ws: WebSocket;
  try {
    ws = new WebSocket(`ws://${location.host}/live`);
  } catch {
    again();
    return;
  }
  let retried = false;
  const retry = (): void => {
    if (retried) return;
    retried = true;
    again();
  };
  ws.onopen = () => ws.send(JSON.stringify({ type: 'hello', role }));
  ws.onmessage = (ev) => {
    try {
      onFrame(JSON.parse(String(ev.data)));
    } catch {
      // malformed frame: ignore, never show anything
    }
  };
  ws.onclose = retry;
  ws.onerror = () => {
    try {
      ws.close();
    } catch {
      // already closed
    }
    retry();
  };
}
