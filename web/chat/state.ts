import type { ChatFrame, ChatMessage } from '../../src/chat/types.ts';

export function applyFrame(list: ChatMessage[], frame: ChatFrame, limit = 50): ChatMessage[] {
  let next: ChatMessage[];
  switch (frame.type) {
    case 'chatHistory': {
      const seen = new Set(list.map((m) => m.id));
      next = list.slice();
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
