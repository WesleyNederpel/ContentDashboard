import type { Store } from '../db/store.ts';
import { IMPLICIT_PROMOTE_MS, type SessionManager } from '../domain/sessions.ts';
import type { Logger } from '../log.ts';
import { listDonations, DonoLinkError, type DonoLinkDonation } from './client.ts';
import type { DonoLinkLink } from './link.ts';

export const WATERMARK_KEY = 'donolink.watermark';

const INTERVAL_MS = 15_000;
const MAX_BACKOFF_MS = 120_000;
const WINDOW_EVERY = 4;
const DEFAULT_REFRESH_BUDGET_MS = 1500;
/** A stalled request must not hold the poller (and every refresh) for minutes. */
const TICK_TIMEOUT_MS = 10_000;

export type StoreResult = 'stored' | 'refund_updated' | 'unchanged' | 'skipped_currency' | 'stored_offline';

/**
 * Stores one donation; returns what happened. Non-EUR is skipped. A new donation older than the open
 * session's start minus 30 min (or, without a session, older than now minus 30 min) is backlog from
 * while the app was offline: it belongs to no session (so not to any credits) but does count for the goal.
 */
export function storeDonation(store: Store, sessions: SessionManager, d: DonoLinkDonation, now: Date): StoreResult {
  if (d.currency !== 'EUR') return 'skipped_currency';
  const name = d.name?.trim();
  const user = name ? { id: `donolink:${name.toLowerCase()}`, login: name.toLowerCase(), name } : null;
  // One transaction: a failure after markSeen must not leave the id seen without its event (it would be lost for good).
  return store.transaction((): StoreResult => {
    // Dedup first: a donation seen before only updates its refund and never opens a session.
    if (!store.markSeen('donolink', d.id, d.occurredAt)) {
      return store.updateRefund('donolink', d.id, d.refundedCents) ? 'refund_updated' : 'unchanged';
    }
    const open = store.getOpenSession();
    const anchor = open ? open.startedAt : now;
    if (d.occurredAt.getTime() < anchor.getTime() - IMPLICIT_PROMOTE_MS) {
      store.insertOfflineDonation({
        externalId: d.id,
        name: name || null,
        cents: d.cents,
        refundedCents: d.refundedCents,
        occurredAt: d.occurredAt,
      });
      return 'stored_offline';
    }
    const inserted = store.insertEvent({
      sessionId: sessions.sessionForPaid(d.occurredAt),
      source: 'donolink',
      externalId: d.id,
      type: 'donation',
      user,
      amount: d.cents,
      refundedCents: d.refundedCents,
      currency: d.currency,
      occurredAt: d.occurredAt,
      raw: d.raw,
    });
    return inserted ? 'stored' : 'unchanged';
  });
}

interface PollerDeps {
  store: Store;
  sessions: SessionManager;
  link: Pick<DonoLinkLink, 'key' | 'report'>;
  fetch: typeof fetch;
  apiUrl: string;
  log: Logger;
  now: () => Date;
  setTimer?: typeof setTimeout;
  clearTimer?: typeof clearTimeout;
}

/** Rejects as soon as the signal aborts, so a fetch that ignores its signal cannot hold a tick open. */
function abortable<T>(work: Promise<T>, signal: AbortSignal): Promise<T> {
  if (signal.aborted) return Promise.reject(new Error('aborted'));
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(new Error('aborted'));
    signal.addEventListener('abort', onAbort, { once: true });
    work.then(
      (v) => {
        signal.removeEventListener('abort', onAbort);
        resolve(v);
      },
      (e: unknown) => {
        signal.removeEventListener('abort', onAbort);
        reject(e);
      },
    );
  });
}

/** Polls DonoLink for new donations and stores them in the session they belong to. The key never reaches logs. */
export class DonoLinkPoller {
  private readonly deps: PollerDeps;
  private readonly setTimer: typeof setTimeout;
  private readonly clearTimer: typeof clearTimeout;
  /** First-use watermark: donations recorded before the app started are not imported. */
  private readonly startedAt: Date;
  private readonly warnedCurrency = new Set<string>();

  private active = false;
  // Bumped by start/stop so a tick that finishes after stop() never schedules another one.
  private generation = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private scheduledCount = 0;
  private failures = 0;
  private retryAfterMs: number | null = null;
  private running: Promise<void> | null = null;
  private inflight: AbortController | null = null;

  constructor(deps: PollerDeps) {
    this.deps = deps;
    this.setTimer = deps.setTimer ?? setTimeout;
    this.clearTimer = deps.clearTimer ?? clearTimeout;
    this.startedAt = deps.now();
  }

  start(): void {
    if (this.active) return;
    this.active = true;
    this.generation++;
    this.schedule(0);
  }

  stop(): void {
    this.active = false;
    this.generation++;
    if (this.timer !== null) this.clearTimer(this.timer);
    this.timer = null;
    this.inflight?.abort();
  }

  /**
   * One poll (new donations; plus a session window when withWindow: from windowStart, or else from the
   * open session's start). Exposed for tests and refresh.
   */
  tick(withWindow: boolean, signal?: AbortSignal, windowStart: Date | null = null): Promise<void> {
    if (this.running) return Promise.resolve();
    const own = new AbortController();
    this.inflight = own;
    let timedOut = false;
    const timeout = this.setTimer(() => {
      timedOut = true;
      own.abort();
    }, TICK_TIMEOUT_MS);
    const combined = signal ? AbortSignal.any([own.signal, signal]) : own.signal;
    const run = this.poll(withWindow, windowStart, combined, () => timedOut).finally(() => {
      this.clearTimer(timeout);
      if (this.inflight === own) this.inflight = null;
      this.running = null;
    });
    this.running = run;
    return run;
  }

  /**
   * Credits start: tick(true) within budgetMs (default 1500). windowStart is the start of the session the
   * credits are for, which may have just closed; null falls back to the open session. Never throws; logs
   * one warning on timeout/error.
   */
  async refresh(windowStart: Date | null = null, budgetMs: number = DEFAULT_REFRESH_BUDGET_MS): Promise<void> {
    const controller = new AbortController();
    let timedOut = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const budget = new Promise<void>((resolve) => {
      timer = this.setTimer(() => {
        timedOut = true;
        controller.abort();
        resolve();
      }, budgetMs);
    });
    const work = (async () => {
      // A scheduled tick may be running; wait for it, then run our own in the remaining budget.
      if (this.running) await this.running;
      if (controller.signal.aborted) return;
      await this.tick(true, controller.signal, windowStart);
    })();
    try {
      await Promise.race([work, budget]);
    } catch (e) {
      this.deps.log.warn('donolink: refresh failed', { error: e instanceof Error ? e.name : 'unknown' });
    } finally {
      if (timer !== undefined) this.clearTimer(timer);
    }
    if (timedOut) this.deps.log.warn('donolink: refresh budget exceeded');
  }

  private schedule(ms: number): void {
    const gen = this.generation;
    this.timer = this.setTimer(() => {
      this.timer = null;
      void this.scheduledTick(gen);
    }, ms);
  }

  private async scheduledTick(gen: number): Promise<void> {
    if (gen !== this.generation) return;
    this.scheduledCount++;
    await this.tick(this.scheduledCount % WINDOW_EVERY === 0);
    if (gen !== this.generation || !this.active) return;
    this.schedule(this.nextDelay());
  }

  private nextDelay(): number {
    if (this.failures === 0) return INTERVAL_MS;
    if (this.retryAfterMs !== null) return this.retryAfterMs;
    return Math.min(INTERVAL_MS * 2 ** (this.failures - 1), MAX_BACKOFF_MS);
  }

  private watermark(): { since: Date; stored: boolean } {
    const raw = this.deps.store.getState(WATERMARK_KEY);
    const t = raw ? Date.parse(raw) : Number.NaN;
    return Number.isNaN(t) ? { since: this.startedAt, stored: false } : { since: new Date(t), stored: true };
  }

  private async poll(withWindow: boolean, windowStart: Date | null, signal: AbortSignal, timedOut: () => boolean): Promise<void> {
    const { store, sessions, link, log } = this.deps;
    const key = link.key;
    if (key === null) {
      this.failures = 0;
      this.retryAfterMs = null;
      return;
    }
    const client = { fetch: this.deps.fetch, apiUrl: this.deps.apiUrl, signal };
    try {
      const { since, stored } = this.watermark();
      const donations = await abortable(listDonations(client, key, since), signal);
      if (withWindow) {
        const open = store.getOpenSession();
        const from = windowStart ?? (open && !open.isTest ? open.startedAt : null);
        if (from) donations.push(...(await abortable(listDonations(client, key, from), signal)));
      }
      // The key was removed or replaced while the request ran: its answer must not be stored.
      if (signal.aborted || link.key !== key) return;

      let latest = since.getTime();
      for (const d of donations) {
        if (storeDonation(store, sessions, d, this.deps.now()) === 'skipped_currency' && !this.warnedCurrency.has(d.id)) {
          this.warnedCurrency.add(d.id);
          log.warn('donolink: skipped non-EUR donation');
        }
        latest = Math.max(latest, d.recordedAt.getTime());
      }
      if (!stored || latest > since.getTime()) store.setState(WATERMARK_KEY, new Date(latest).toISOString());

      if (this.failures > 0) log.info('donolink: poll recovered');
      this.failures = 0;
      this.retryAfterMs = null;
      link.report('ok');
    } catch (caught) {
      // stop() or the refresh budget ended this poll: not a DonoLink failure. The tick timeout is one.
      if (signal.aborted && !timedOut()) return;
      const e = signal.aborted ? new DonoLinkError('network', 'donolink request timed out') : caught;
      this.failures++;
      this.retryAfterMs = e instanceof DonoLinkError ? e.retryAfterMs : null;
      // Like the success path: an answer for a key that was replaced or removed meanwhile says nothing about the current one.
      if (e instanceof DonoLinkError && link.key === key) link.report(e);
      if (this.failures === 1) {
        log.warn('donolink: poll failed', { kind: e instanceof DonoLinkError ? e.kind : e instanceof Error ? e.name : 'unknown' });
      }
    }
  }
}
