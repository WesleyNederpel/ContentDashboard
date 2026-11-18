import type { Store } from '../db/store.ts';
import type { SessionOrigin, SessionRow } from './types.ts';

export interface SessionSummary {
  id: number;
  startedAt: string;
  endedAt: string | null;
  origin: SessionOrigin;
  chatters: number;
  messages: number;
  subs: number;
  giftsubs: number;
  bits: number;
}

export function summarize(store: Store, session: SessionRow): SessionSummary {
  let subs = 0;
  let giftsubs = 0;
  let bits = 0;
  for (const e of store.events(session.id)) {
    if ((e.type === 'sub' || e.type === 'resub') && !e.gifted) subs += 1;
    else if (e.type === 'giftsub') giftsubs += e.amount;
    else if (e.type === 'cheer') bits += e.amount;
  }
  const chat = store.chatCounts(session.id);
  return {
    id: session.id,
    startedAt: session.startedAt.toISOString(),
    endedAt: session.endedAt ? session.endedAt.toISOString() : null,
    origin: session.origin,
    chatters: chat.length,
    messages: chat.reduce((n, c) => n + c.count, 0),
    subs,
    giftsubs,
    bits,
  };
}
