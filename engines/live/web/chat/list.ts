import type { ChatFrame, ChatMessage } from '../../src/chat/types.ts';
import { buildNode } from './live.ts';
import type { ViewNode } from './render.ts';
import { applyFrame } from './state.ts';

const LIMIT = 50;

export function isChatFrame(v: unknown): v is ChatFrame {
  if (typeof v !== 'object' || v === null) return false;
  const t = (v as { type?: unknown }).type;
  return t === 'chat' || t === 'chatRemove' || t === 'chatHistory';
}

/** Keeps the messages in `listEl` in step with the chat frames it is given. */
export function chatList(listEl: HTMLElement, render: (m: ChatMessage) => ViewNode): (frame: ChatFrame) => void {
  const shown = new Map<string, HTMLElement>();
  let messages: ChatMessage[] = [];
  return (frame) => {
    messages = applyFrame(messages, frame, LIMIT);
    const keep = new Set(messages.map((m) => m.id));
    for (const [id, el] of shown) {
      if (keep.has(id)) continue;
      el.remove();
      shown.delete(id);
    }
    for (const m of messages) {
      if (shown.has(m.id)) continue;
      try {
        const el = buildNode(render(m));
        // A badge that does not load would show its title as text in front of the name.
        for (const img of el.querySelectorAll('img.badge')) img.addEventListener('error', () => img.remove());
        shown.set(m.id, el);
        listEl.appendChild(el);
      } catch {
        // one malformed message must never block the ones after it
      }
    }
  };
}
