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
    // A session closed here because its stream.offline was missed belongs to an earlier stream: never reopen it.
    let missedId: number | null = null;
    if (open?.origin === 'implicit') {
      if (startedAt.getTime() - open.startedAt.getTime() < IMPLICIT_PROMOTE_MS) {
        const earliest = open.startedAt < startedAt ? open.startedAt : startedAt;
        this.#store.updateSession(open.id, { origin: 'stream_online', startedAt: earliest });
        return open.id;
      }
      this.#store.closeSession(open.id, this.#store.lastActivityAt(open.id) ?? open.startedAt);
    } else if (open) {
      const lastActivity = this.#store.lastActivityAt(open.id) ?? open.startedAt;
      const missedOffline = startedAt.getTime() - open.startedAt.getTime() > REOPEN_WINDOW_MS;
      if (!missedOffline && now.getTime() - lastActivity.getTime() <= STALE_MS) return open.id;
      this.#store.closeSession(open.id, lastActivity);
      if (missedOffline) missedId = open.id;
    }

    const last = this.#store.getLastClosedSession('implicit');
    if (last?.endedAt && last.id !== missedId && startedAt.getTime() - last.endedAt.getTime() <= REOPEN_WINDOW_MS) {
      this.#store.reopenSession(last.id);
      return last.id;
    }
    return this.#store.openSession('stream_online', startedAt);
  }

  /**
   * Reconcile when Twitch says the channel is not live: an open non-implicit session missed its
   * stream.offline and is closed at its last activity. Implicit sessions (paid before going live) stay.
   */
  closeIfOffline(): boolean {
    const open = this.#store.getOpenSession();
    if (!open || open.origin === 'implicit') return false;
    this.#store.closeSession(open.id, this.#store.lastActivityAt(open.id) ?? open.startedAt);
    return true;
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
