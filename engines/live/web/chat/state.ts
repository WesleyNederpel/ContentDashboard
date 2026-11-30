import type { ChatFrame, ChatMessage } from '../../src/chat/types.ts';

export function applyFrame(list: ChatMessage[], frame: ChatFrame, limit = 50): ChatMessage[] {
  let next: ChatMessage[];
  switch (frame.type) {
    case 'chatHistory': {
      // A non-empty history is the server's truth (drops messages deleted while disconnected).
      // An empty one means the app restarted with no history: keep what is on screen.
      if (frame.messages.length === 0) {
        next = list.slice();
        break;
      }
      const seen = new Set<string>();
      next = [];
      for (const m of frame.messages) {
        if (seen.has(m.id)) continue;
        seen.add(m.id);
        next.push(m);
      }
      break;
    }
    case 'chat':
      next = list.some((m) => m.id === frame.message.id) ? list.slice() : [...list, frame.message];
      break;
    case 'chatRemove': {
      const r = frame.removal;
      next = list.filter((m) => {
        if (r.by === 'id') return m.id !== r.id;
        if (r.by === 'user') return !(m.platform === r.platform && m.userId === r.userId);
        return m.platform !== r.platform;
      });
      break;
    }
  }
  return next.length > limit ? next.slice(next.length - limit) : next;
}
