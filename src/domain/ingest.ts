import type { Store } from '../db/store.ts';
import type { SessionManager } from './sessions.ts';
import type { NormalizedEvent } from './types.ts';

export type IngestResult = 'stored' | 'duplicate' | 'ignored';

/**
 * Applies normalized EventSub events to the store. Bots and the own channel are
 * deliberately not filtered here: the snapshot does that, so the exclusion list
 * also works retroactively.
 */
export class Ingest {
  readonly #store: Store;
  readonly #sessions: SessionManager;

  constructor(store: Store, sessions: SessionManager) {
    this.#store = store;
    this.#sessions = sessions;
  }

  handle(e: NormalizedEvent, now: Date): IngestResult {
    switch (e.kind) {
      case 'streamOnline':
        this.#sessions.onStreamOnline(e.startedAt, now);
        return 'stored';
      case 'streamOffline':
        this.#sessions.onStreamOffline(e.endedAt);
        return 'stored';
      case 'chat': {
        const sessionId = this.#sessions.sessionForChat();
        if (sessionId === null) return 'ignored';
        if (!this.#store.markSeen('twitch', e.externalId, e.at)) return 'duplicate';
        this.#store.incrementChat(sessionId, e.user, e.at);
        return 'stored';
      }
      case 'paid': {
        // Dedup first: a duplicate must never open an implicit session.
        if (!this.#store.markSeen('twitch', e.externalId, e.at)) return 'duplicate';
        const sessionId = this.#sessions.sessionForPaid(e.at);
        const inserted = this.#store.insertEvent({
          sessionId,
          source: 'twitch',
          externalId: e.externalId,
          type: e.type,
          user: e.user,
          amount: e.amount,
          currency: null,
          occurredAt: e.at,
          raw: e.raw,
        });
        return inserted ? 'stored' : 'duplicate';
      }
    }
  }
}
