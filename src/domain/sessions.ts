import type { Store } from '../db/store.ts';

export const REOPEN_WINDOW_MS = 15 * 60_000;
export const IMPLICIT_PROMOTE_MS = 30 * 60_000;
export const STALE_MS = 12 * 3_600_000;

export class SessionManager {
  readonly #store: Store;

  constructor(store: Store) {
    this.#store = store;
  }

  /** Applies the StreamOnline rules and returns the id of the session that is now open. */
  onStreamOnline(startedAt: Date, now: Date): number {
    const open = this.#store.getOpenSession();
    if (open?.origin === 'implicit') {
      if (startedAt.getTime() - open.startedAt.getTime() < IMPLICIT_PROMOTE_MS) {
        const earliest = open.startedAt < startedAt ? open.startedAt : startedAt;
        this.#store.updateSession(open.id, { origin: 'stream_online', startedAt: earliest });
        return open.id;
      }
      this.#store.closeSession(open.id, this.#store.lastActivityAt(open.id) ?? open.startedAt);
    } else if (open) {
      const lastActivity = this.#store.lastActivityAt(open.id) ?? open.startedAt;
      if (now.getTime() - lastActivity.getTime() <= STALE_MS) return open.id;
      this.#store.closeSession(open.id, lastActivity);
    }

    const last = this.#store.getLastClosedSession('implicit');
    if (last?.endedAt && startedAt.getTime() - last.endedAt.getTime() <= REOPEN_WINDOW_MS) {
      this.#store.reopenSession(last.id);
      return last.id;
    }
    return this.#store.openSession('stream_online', startedAt);
  }

  onStreamOffline(endedAt: Date): void {
    const open = this.#store.getOpenSession();
    if (open) this.#store.closeSession(open.id, endedAt);
  }

  /** Paid events open an implicit session when none is open. */
  sessionForPaid(at: Date): number {
    return this.#store.getOpenSession()?.id ?? this.#store.openSession('implicit', at);
  }

  /** Chat never opens a session. */
  sessionForChat(): number | null {
    return this.#store.getOpenSession()?.id ?? null;
  }

  startManual(now: Date): number {
    this.closeManual(now);
    return this.#store.openSession('manual', now);
  }

  closeManual(now: Date): void {
    this.onStreamOffline(now);
  }
}
