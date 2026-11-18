import type { ChatFrame, ChatMessage } from '../../src/chat/types.ts';
import { parseParams } from './params.ts';
import { renderMessage, type ViewNode } from './render.ts';
import { applyFrame } from './state.ts';

const RECONNECT_MS = 5000;
const LIMIT = 50;

const params = parseParams(location.search);
document.documentElement.style.setProperty('--size', `${params.size}px`);
document.documentElement.style.setProperty('--bg', String(params.bg));

const listEl = document.getElementById('chat') as HTMLElement;
const shown = new Map<string, HTMLElement>();
let messages: ChatMessage[] = [];

function build(n: ViewNode): HTMLElement {
  const el = document.createElement(n.tag);
  if (n.className) el.className = n.className;
  if (n.text !== undefined) el.textContent = n.text;
  if (n.attrs) for (const [k, v] of Object.entries(n.attrs)) el.setAttribute(k, v);
  if (n.style) for (const [k, v] of Object.entries(n.style)) el.style.setProperty(k, v);
  if (n.children) for (const c of n.children) el.appendChild(build(c));
  return el;
}

function paint(): void {
  const keep = new Set(messages.map((m) => m.id));
  for (const [id, el] of shown) {
    if (keep.has(id)) continue;
    el.remove();
    shown.delete(id);
  }
  for (const m of messages) {
    if (shown.has(m.id)) continue;
    try {
      const el = build(renderMessage(m));
      shown.set(m.id, el);
      listEl.appendChild(el);
    } catch {
      // one malformed message must never block the ones after it
    }
  }
}

function isFrame(v: unknown): v is ChatFrame {
  if (typeof v !== 'object' || v === null) return false;
  const t = (v as { type?: unknown }).type;
  return t === 'chat' || t === 'chatRemove' || t === 'chatHistory';
}

function connect(): void {
  let ws: WebSocket;
  try {
    ws = new WebSocket(`ws://${location.host}/live`);
  } catch {
    setTimeout(connect, RECONNECT_MS);
    return;
  }
  let retried = false;
  const retry = (): void => {
    if (retried) return;
    retried = true;
    setTimeout(connect, RECONNECT_MS);
  };
  ws.onopen = () => ws.send(JSON.stringify({ type: 'hello', role: 'chat' }));
  ws.onmessage = (ev) => {
    try {
      const frame: unknown = JSON.parse(String(ev.data));
      if (!isFrame(frame)) return;
      messages = applyFrame(messages, frame, LIMIT);
      paint();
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

connect();
