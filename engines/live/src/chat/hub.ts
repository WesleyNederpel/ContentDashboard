import type { ChatFrame, ChatMessage, ChatRemoval } from './types.ts';

type Subscriber = (f: ChatFrame) => void;

/** In-memory chat history (nothing persisted) plus fan-out to subscribers. */
export class ChatHub {
  private readonly limit: number;
  private messages: ChatMessage[] = [];
  private readonly subscribers = new Set<Subscriber>();

  constructor(limit = 50) {
    this.limit = limit;
  }

  add(m: ChatMessage): void {
    if (this.messages.some((x) => x.id === m.id)) return; // EventSub can redeliver
    this.messages.push(m);
    if (this.messages.length > this.limit) this.messages.splice(0, this.messages.length - this.limit);
    this.emit({ type: 'chat', message: m });
  }

  remove(r: ChatRemoval): void {
    this.messages = this.messages.filter((m) => {
      if (r.by === 'id') return m.id !== r.id;
      if (r.by === 'user') return !(m.platform === r.platform && m.userId === r.userId);
      return m.platform !== r.platform;
    });
    this.emit({ type: 'chatRemove', removal: r });
  }

  history(): ChatMessage[] {
    return [...this.messages];
  }

  subscribe(fn: Subscriber): () => void {
    this.subscribers.add(fn);
    return () => {
      this.subscribers.delete(fn);
    };
  }

  private emit(f: ChatFrame): void {
    for (const fn of [...this.subscribers]) {
      try {
        fn(f);
      } catch {
        // a broken subscriber must not block the others
      }
    }
  }
}
