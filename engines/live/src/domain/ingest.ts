import type { Store } from '../db/store.ts';
import type { SessionManager } from './sessions.ts';
import type { NormalizedEvent } from './types.ts';

export type IngestResult = 'stored' | 'duplicate' | 'ignored';
export type ReconcileResult = 'opened' | 'closed' | 'unchanged';

/** stream.online carries no stable id across deliveries; the stream start identifies the broadcast. */
function onlineKey(startedAt: Date): string {
  return `stream.online:${startedAt.toISOString()}`;
}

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
        // A re-delivery must not run the session rules again (it could look like a missed offline).
        if (!this.#store.markSeen('twitch', onlineKey(e.startedAt), now)) return 'duplicate';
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
          gifted: e.gifted ?? false,
          currency: null,
          occurredAt: e.at,
          raw: e.raw,
        });
        return inserted ? 'stored' : 'duplicate';
      }
    }
  }

  /**
   * Applies the live state that Helix reports (startedAt, or null when offline) to catch a missed
   * stream.online or stream.offline. An open session while live is left alone. A "live" report for a
   * stream that started before the last session ended is Helix lag after stream.offline and is ignored.
   */
  reconcile(liveStartedAt: Date | null, now: Date): ReconcileResult {
    if (liveStartedAt === null) return this.#sessions.closeIfOffline(now) ? 'closed' : 'unchanged';
    if (this.#sessions.sessionForChat() !== null) return 'unchanged';
    const lastEnded = this.#store.getLastClosedSession()?.endedAt;
    if (lastEnded && liveStartedAt.getTime() <= lastEnded.getTime()) return 'unchanged';
    this.#store.markSeen('twitch', onlineKey(liveStartedAt), now);
    this.#sessions.onStreamOnline(liveStartedAt, now);
    return 'opened';
  }
}
