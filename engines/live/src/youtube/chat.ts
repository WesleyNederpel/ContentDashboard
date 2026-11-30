import type { ChatHub } from '../chat/hub.ts';
import type { Logger } from '../log.ts';
import type { AppStatus } from '../status.ts';
import { AuthError } from '../twitch/auth.ts';
import type { YouTubeAuth } from './auth.ts';
import { normalizeYouTubeItem } from './normalize.ts';
import {
  ChatEnded,
  checkYtResponse,
  PermanentYtError,
  QuotaExceeded,
  RateLimited,
  Unauthorized,
  type OpenStream,
} from './stream.ts';

export interface YouTubeChatDeps {
  auth: YouTubeAuth;
  status: AppStatus;
  log: Logger;
  hub: ChatHub;
  /** True while a Twitch stream session is open; YouTube is only read then. */
  isLive: () => boolean;
  fetch: typeof fetch;
  openStream: OpenStream;
  apiUrl: string;
  now?: () => Date;
  setTimer?: typeof setTimeout;
  clearTimer?: typeof clearTimeout;
}

type Timer = ReturnType<typeof setTimeout>;

const TICK_MS = 60_000;
const REOPEN_MS = 2_000;
const INITIAL_BACKOFF_MS = 5_000;
const MAX_BACKOFF_MS = 60_000;

function errName(e: unknown): string {
  return e instanceof Error ? e.name : 'Error';
}

// YouTube API quota resets at midnight Pacific Time.
const quotaDayFormat = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/Los_Angeles',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});
function quotaDay(d: Date): string {
  return quotaDayFormat.format(d);
}

function liveChatIdOf(body: unknown): string | null {
  if (typeof body !== 'object' || body === null) return null;
  const items = (body as { items?: unknown }).items;
  const first: unknown = Array.isArray(items) ? items[0] : undefined;
  const snippet = typeof first === 'object' && first !== null ? (first as { snippet?: unknown }).snippet : undefined;
  const id = typeof snippet === 'object' && snippet !== null ? (snippet as { liveChatId?: unknown }).liveChatId : undefined;
  return typeof id === 'string' && id !== '' ? id : null;
}

/**
 * Reads the live chat of the channel's active YouTube broadcast into the chat hub, but only while a
 * Twitch session is open. Every 60 s it checks whether a stream should be open; one runs at a time.
 */
export class YouTubeChat {
  readonly #d: YouTubeChatDeps;
  readonly #now: () => Date;
  readonly #setTimer: typeof setTimeout;
  readonly #clearTimer: typeof clearTimeout;

  #running = false;
  #tickTimer: Timer | null = null;
  #retryTimer: Timer | null = null;
  #abort: AbortController | null = null;
  #looking = false;
  #chatId: string | null = null;
  #pageToken: string | null = null;
  #backoffMs = INITIAL_BACKOFF_MS;
  /** Pacific date on which the quota ran out; no calls until that date changes. */
  #quotaDay: string | null = null;
  /** A permanent refusal: no calls until the app restarts (or the user logs in again). */
  #refused = false;
  /** One quiet retry with a fresh token per 401; a second 401 in a row is a normal, logged failure. */
  #tokenRetried = false;

  constructor(deps: YouTubeChatDeps) {
    this.#d = deps;
    this.#now = deps.now ?? (() => new Date());
    this.#setTimer = deps.setTimer ?? setTimeout;
    this.#clearTimer = deps.clearTimer ?? clearTimeout;
  }

  /** Starts the minute check, or checks right away when already running (e.g. after a login). */
  start(): void {
    this.#refused = false;
    this.#backoffMs = INITIAL_BACKOFF_MS;
    if (!this.#running) {
      this.#running = true;
      this.#scheduleTick();
    }
    void this.#tick();
  }

  stop(): void {
    this.#running = false;
    if (this.#tickTimer) this.#clearTimer(this.#tickTimer);
    this.#tickTimer = null;
    this.#close();
  }

  #scheduleTick(): void {
    this.#tickTimer = this.#setTimer(() => {
      this.#tickTimer = null;
      if (!this.#running) return;
      this.#scheduleTick();
      void this.#tick();
    }, TICK_MS);
  }

  #close(): void {
    if (this.#retryTimer) this.#clearTimer(this.#retryTimer);
    this.#retryTimer = null;
    this.#abort?.abort();
    this.#abort = null;
  }

  /** Closes any stream and forgets the chat, so the next tick starts with a fresh broadcast lookup. */
  #forgetChat(): void {
    this.#close();
    this.#chatId = null;
    this.#pageToken = null;
    this.#backoffMs = INITIAL_BACKOFF_MS;
    this.#d.status.youtube = 'idle';
  }

  /** False (and the status set) when the auth state or a quota/permanent error forbids calls. */
  #mayCall(): boolean {
    const state = this.#d.auth.state;
    if (state === 'not_configured' || state === 'needs_login') {
      this.#close();
      this.#d.status.youtube = state;
      return false;
    }
    if (this.#quotaDay !== null) {
      if (this.#quotaDay === quotaDay(this.#now())) return false;
      this.#quotaDay = null;
      this.#d.log.info('YouTube quota period ended; resuming');
    }
    return !this.#refused;
  }

  /** A throwing isLive (database) must never crash the app: treat it as not live. */
  #live(): boolean {
    try {
      return this.#d.isLive();
    } catch (e) {
      this.#d.log.error('YouTube live check failed', { error: errName(e) });
      return false;
    }
  }

  async #tick(): Promise<void> {
    if (!this.#running || !this.#mayCall()) return;
    if (!this.#live()) {
      this.#forgetChat();
      return;
    }
    if (this.#abort || this.#retryTimer || this.#looking) return;
    this.#looking = true;
    try {
      const token = await this.#d.auth.accessToken();
      const res = await this.#d.fetch(`${this.#d.apiUrl}/liveBroadcasts?part=snippet&broadcastStatus=active&broadcastType=all`, {
        headers: { authorization: `Bearer ${token}` },
      });
      await checkYtResponse(res);
      this.#tokenRetried = false;
      const chatId = liveChatIdOf(await res.json());
      if (!this.#running || !this.#live() || !this.#mayCall()) return;
      if (!chatId) {
        this.#forgetChat();
        return;
      }
      if (chatId !== this.#chatId) {
        this.#chatId = chatId;
        this.#pageToken = null;
      }
      void this.#read(chatId);
    } catch (e) {
      this.#fail(e, false);
    } finally {
      this.#looking = false;
    }
  }

  async #read(chatId: string): Promise<void> {
    const ac = new AbortController();
    this.#abort = ac;
    this.#d.status.youtube = 'connected';
    try {
      const token = await this.#d.auth.accessToken();
      if (ac.signal.aborted) return;
      // Opened without a page token, the first page is the chat's recent history: never replay it.
      let skipFirst = this.#pageToken === null;
      const stream = this.#d.openStream({ liveChatId: chatId, pageToken: this.#pageToken, token, signal: ac.signal });
      for await (const page of stream) {
        if (ac.signal.aborted) return;
        if (page.nextPageToken) this.#pageToken = page.nextPageToken;
        this.#backoffMs = INITIAL_BACKOFF_MS;
        this.#tokenRetried = false;
        this.#d.status.youtube = 'connected';
        if (skipFirst) skipFirst = false;
        else this.#deliver(page.items);
      }
      if (ac.signal.aborted) return;
      this.#abort = null;
      this.#scheduleReopen(REOPEN_MS);
    } catch (e) {
      if (ac.signal.aborted) return;
      this.#abort = null;
      this.#fail(e, true);
    }
  }

  #deliver(items: unknown[]): void {
    for (const item of items) {
      const r = normalizeYouTubeItem(item);
      if (!r) continue;
      if ('message' in r) this.#d.hub.add(r.message);
      else this.#d.hub.remove(r.removal);
    }
  }

  #fail(e: unknown, retry: boolean): void {
    const { log, status } = this.#d;
    if (e instanceof QuotaExceeded) {
      this.#close();
      this.#quotaDay = quotaDay(this.#now());
      status.youtube = 'error';
      log.error('YouTube API quota exceeded; live chat paused until midnight Pacific Time');
      return;
    }
    if (e instanceof PermanentYtError) {
      this.#close();
      this.#refused = true;
      status.youtube = 'error';
      log.error('YouTube API refused the live chat request; live chat stopped until restart', { error: errName(e) });
      return;
    }
    if (e instanceof ChatEnded) {
      // The broadcast is over: the next tick looks for a new one through liveBroadcasts.
      this.#forgetChat();
      log.info('YouTube live chat ended', { reason: e.reason });
      return;
    }
    if (e instanceof Unauthorized && !this.#tokenRetried) {
      // Usually the token expired during a long read: get a fresh one and carry on without noise.
      this.#tokenRetried = true;
      this.#d.auth.invalidate();
      if (retry) this.#scheduleReopen(0);
      return;
    }
    if (e instanceof AuthError) {
      // auth logs the cause itself; the next tick retries while its state is 'error'.
      status.youtube = this.#d.auth.state === 'needs_login' ? 'needs_login' : 'error';
      return;
    }
    // A short-term rate limit is not a failure of the connection: keep the status, just back off.
    if (!(e instanceof RateLimited)) status.youtube = 'error';
    log.warn('YouTube live chat request failed; retrying', { error: errName(e) });
    if (!retry) return; // a failed lookup is retried by the next tick
    const delay = this.#backoffMs;
    this.#backoffMs = Math.min(this.#backoffMs * 2, MAX_BACKOFF_MS);
    this.#scheduleReopen(delay);
  }

  #scheduleReopen(ms: number): void {
    if (!this.#running) return;
    this.#retryTimer = this.#setTimer(() => {
      this.#retryTimer = null;
      const chatId = this.#chatId;
      if (!this.#running || !chatId || !this.#mayCall() || !this.#live()) return;
      void this.#read(chatId);
    }, ms);
  }
}
