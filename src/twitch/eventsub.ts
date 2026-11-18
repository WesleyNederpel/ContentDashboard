import type { Config } from '../config.ts';
import type { Ingest } from '../domain/ingest.ts';
import type { Logger } from '../log.ts';
import { TWITCH_CHAT_TYPES } from '../chat/twitch.ts';
import type { AppStatus } from '../status.ts';
import type { TwitchAuth } from './auth.ts';
import { normalize } from './normalize.ts';

type Condition = (broadcasterId: string) => Record<string, string>;
const broadcaster: Condition = (id) => ({ broadcaster_user_id: id });
const broadcasterAndUser: Condition = (id) => ({ broadcaster_user_id: id, user_id: id });

export const SUBSCRIPTIONS: ReadonlyArray<{ type: string; version: '1'; condition: Condition }> = [
  { type: 'channel.chat.message', version: '1', condition: broadcasterAndUser },
  { type: 'channel.subscribe', version: '1', condition: broadcaster },
  { type: 'channel.subscription.message', version: '1', condition: broadcaster },
  { type: 'channel.subscription.gift', version: '1', condition: broadcaster },
  { type: 'channel.cheer', version: '1', condition: broadcaster },
  { type: 'stream.online', version: '1', condition: broadcaster },
  { type: 'stream.offline', version: '1', condition: broadcaster },
  // Chat overlay only: moderation and notifications, never part of the credits.
  { type: 'channel.chat.message_delete', version: '1', condition: broadcasterAndUser },
  { type: 'channel.chat.clear_user_messages', version: '1', condition: broadcasterAndUser },
  { type: 'channel.chat.clear', version: '1', condition: broadcasterAndUser },
  { type: 'channel.chat.notification', version: '1', condition: broadcasterAndUser },
];

export interface SocketLike {
  onmessage: ((ev: { data: string }) => void) | null;
  onclose: (() => void) | null;
  onerror: (() => void) | null;
  close(): void;
}

export interface EventSubDeps {
  auth: TwitchAuth;
  ingest: Ingest;
  status: AppStatus;
  log: Logger;
  config: Config;
  /** Receives every chat-related notification (channel.chat.message and the chat-only types). */
  chat?: (type: string, event: unknown) => void;
  connect?: (url: string) => SocketLike;
  fetch?: typeof fetch;
  now?: () => Date;
  setTimer?: typeof setTimeout;
  clearTimer?: typeof clearTimeout;
}

type Timer = ReturnType<typeof setTimeout>;
/**
 * auth: no usable token (refresh failed or unavailable); rejected: 401 again after a refresh;
 * permanent: Twitch refuses this type (400/403/404), retrying will not help; failed: transient.
 */
type SubResult = 'ok' | 'auth' | 'rejected' | 'permanent' | 'failed';
const PERMANENT_STATUSES = new Set([400, 403, 404]);

const INITIAL_BACKOFF_MS = 1000;
const MAX_BACKOFF_MS = 30_000;
const KEEPALIVE_MARGIN_MS = 2000;
// Twitch sends session_welcome right after connecting; no welcome in this time means a dead connection.
const WELCOME_TIMEOUT_MS = 15_000;
const DEFAULT_KEEPALIVE_S = 10;
const MAX_WARNED = 50;

function isObj(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/** Remote strings reach the log only in this restricted form, never free-form. */
function safeLabel(v: unknown): string {
  return typeof v === 'string' && /^[a-z0-9._]{1,64}$/.test(v) ? v : 'invalid';
}

function errName(e: unknown): string {
  return e instanceof Error ? e.name : 'Error';
}

class UnexpectedResponse extends Error {
  constructor() {
    super('Unexpected Helix response shape');
    this.name = 'UnexpectedResponse';
  }
}

/** Helix GET /streams: data[0] with type 'live' and started_at when live, empty data when not. */
function parseLive(body: unknown): Date | null {
  if (!isObj(body) || !Array.isArray(body.data)) throw new UnexpectedResponse();
  const stream: unknown = body.data[0];
  if (stream === undefined) return null;
  if (!isObj(stream) || typeof stream.started_at !== 'string') throw new UnexpectedResponse();
  if (stream.type !== 'live') return null;
  const startedAt = new Date(stream.started_at);
  if (Number.isNaN(startedAt.getTime())) throw new UnexpectedResponse();
  return startedAt;
}

export class EventSubClient {
  readonly #auth: TwitchAuth;
  readonly #ingest: Ingest;
  readonly #status: AppStatus;
  readonly #log: Logger;
  readonly #config: Config;
  readonly #chat: ((type: string, event: unknown) => void) | undefined;
  readonly #connect: (url: string) => SocketLike;
  readonly #fetch: typeof fetch;
  readonly #now: () => Date;
  readonly #setTimer: typeof setTimeout;
  readonly #clearTimer: typeof clearTimeout;

  #running = false;
  #current: SocketLike | null = null;
  #pending: SocketLike | null = null;
  #watchdog: Timer | null = null;
  #retry: Timer | null = null;
  #watchdogMs = WELCOME_TIMEOUT_MS;
  #backoffMs = INITIAL_BACKOFF_MS;
  readonly #warned = new Set<string>();

  constructor(deps: EventSubDeps) {
    this.#auth = deps.auth;
    this.#ingest = deps.ingest;
    this.#status = deps.status;
    this.#log = deps.log;
    this.#config = deps.config;
    this.#chat = deps.chat;
    this.#connect = deps.connect ?? ((url) => new WebSocket(url) as unknown as SocketLike);
    this.#fetch = deps.fetch ?? fetch;
    this.#now = deps.now ?? (() => new Date());
    this.#setTimer = deps.setTimer ?? setTimeout;
    this.#clearTimer = deps.clearTimer ?? clearTimeout;
  }

  /** Connects when Twitch is usable; otherwise only reflects the auth state in the status. Safe to call again. */
  start(): void {
    const state = this.#auth.state;
    this.#status.twitchLogin = this.#auth.login;
    // 'error' is transient (e.g. no network yet at startup): connect anyway, accessToken() revalidates.
    if (state !== 'ok' && state !== 'error') {
      this.#halt(state);
      return;
    }
    if (!this.#hasCredentials()) {
      // E.g. secrets.bin unreadable: connecting would only fail every 30 s. auth.onRecovered starts us again.
      this.#halt('error');
      return;
    }
    if (this.#running) return;
    this.#running = true;
    this.#backoffMs = INITIAL_BACKOFF_MS;
    this.#status.twitch = state === 'error' ? 'error' : 'connecting';
    this.#open();
  }

  #hasCredentials(): boolean {
    return Boolean(this.#auth.clientId && this.#auth.userId);
  }

  stop(): void {
    this.#running = false;
    this.#teardown();
  }

  #halt(status: AppStatus['twitch']): void {
    this.#running = false;
    this.#teardown();
    this.#status.twitch = status;
  }

  #teardown(): void {
    this.#clearWatchdog();
    if (this.#retry) this.#clearTimer(this.#retry);
    this.#retry = null;
    this.#discard(this.#current);
    this.#discard(this.#pending);
    this.#current = null;
    this.#pending = null;
  }

  #discard(sock: SocketLike | null): void {
    if (!sock) return;
    sock.onmessage = null;
    sock.onclose = null;
    sock.onerror = null;
    try {
      sock.close();
    } catch {
      // already closed
    }
  }

  #attach(sock: SocketLike): void {
    sock.onmessage = (ev) => this.#onMessage(sock, ev.data);
    sock.onclose = () => this.#onClose(sock);
    sock.onerror = () => this.#log.warn('EventSub socket error');
  }

  #open(): void {
    let sock: SocketLike;
    try {
      sock = this.#connect(this.#config.eventsubUrl);
    } catch (e) {
      this.#log.error('EventSub connect failed', { error: errName(e) });
      this.#scheduleReconnect();
      return;
    }
    this.#current = sock;
    this.#attach(sock);
    this.#armWatchdog(WELCOME_TIMEOUT_MS);
  }

  #armWatchdog(ms: number): void {
    this.#clearWatchdog();
    this.#watchdogMs = ms;
    this.#watchdog = this.#setTimer(() => {
      this.#watchdog = null;
      this.#log.warn('EventSub connection timed out without messages; reconnecting');
      this.#scheduleReconnect();
    }, ms);
  }

  #clearWatchdog(): void {
    if (this.#watchdog) this.#clearTimer(this.#watchdog);
    this.#watchdog = null;
  }

  #scheduleReconnect(status: AppStatus['twitch'] = 'connecting'): void {
    if (!this.#running) return;
    this.#teardown();
    this.#status.twitch = status;
    const delay = this.#backoffMs;
    this.#backoffMs = Math.min(this.#backoffMs * 2, MAX_BACKOFF_MS);
    this.#retry = this.#setTimer(() => {
      this.#retry = null;
      if (!this.#running) return;
      if (this.#auth.state !== 'ok' && this.#auth.state !== 'error') {
        this.#halt(this.#auth.state);
        return;
      }
      if (!this.#hasCredentials()) {
        this.#halt('error');
        return;
      }
      this.#status.twitch = 'connecting';
      this.#open();
    }, delay);
  }

  #onClose(sock: SocketLike): void {
    if (sock === this.#pending) {
      this.#pending = null;
      this.#log.warn('EventSub reconnect socket closed before it was ready');
      return;
    }
    if (sock !== this.#current) return;
    this.#log.warn('EventSub connection closed; reconnecting');
    this.#scheduleReconnect();
  }

  #onMessage(sock: SocketLike, data: unknown): void {
    if (sock !== this.#current && sock !== this.#pending) return;
    let msg: unknown;
    try {
      msg = JSON.parse(String(data));
    } catch {
      this.#warnOnce('malformed', 'EventSub message ignored (not valid JSON)');
      return;
    }
    if (!isObj(msg) || !isObj(msg.metadata)) {
      this.#warnOnce('malformed', 'EventSub message ignored (unexpected shape)');
      return;
    }
    const meta = msg.metadata;
    if (sock === this.#current && this.#watchdog) this.#armWatchdog(this.#watchdogMs);
    const payload = isObj(msg.payload) ? msg.payload : {};
    try {
      switch (meta.message_type) {
        case 'session_welcome':
          this.#onWelcome(sock, payload);
          break;
        case 'session_keepalive':
          break;
        case 'notification':
          this.#onNotification(meta, payload);
          break;
        case 'session_reconnect':
          if (sock === this.#current) this.#onReconnect(payload);
          break;
        case 'revocation': {
          const sub = isObj(payload.subscription) ? payload.subscription : {};
          const reason = safeLabel(sub.status);
          this.#log.warn('EventSub subscription revoked', { type: safeLabel(sub.type), status: reason });
          if (reason === 'authorization_revoked' || reason === 'user_removed') {
            this.#log.error('Twitch access was revoked; open /auth/twitch to log in again');
            this.#halt('needs_login');
          }
          break;
        }
        default: {
          const t = safeLabel(meta.message_type);
          this.#warnOnce('msg:' + t, 'EventSub message type ignored', { type: t });
        }
      }
    } catch (e) {
      this.#log.error('EventSub message handling failed', { error: errName(e) });
    }
  }

  #warnOnce(key: string, msg: string, meta?: Record<string, unknown>): void {
    if (this.#warned.has(key) || this.#warned.size >= MAX_WARNED) return;
    this.#warned.add(key);
    this.#log.warn(msg, meta);
  }

  #onWelcome(sock: SocketLike, payload: Record<string, unknown>): void {
    const session = isObj(payload.session) ? payload.session : {};
    const sessionId = session.id;
    if (typeof sessionId !== 'string' || sessionId === '') {
      this.#warnOnce('welcome', 'EventSub welcome ignored (no session id)');
      return;
    }
    const kt = typeof session.keepalive_timeout_seconds === 'number' ? session.keepalive_timeout_seconds : DEFAULT_KEEPALIVE_S;
    const timeoutMs = kt * 1000 + KEEPALIVE_MARGIN_MS;

    if (sock === this.#pending) {
      // The session and its subscriptions move along; only the old socket goes.
      const old = this.#current;
      this.#current = sock;
      this.#pending = null;
      this.#discard(old);
      this.#armWatchdog(timeoutMs);
      this.#backoffMs = INITIAL_BACKOFF_MS;
      this.#log.info('EventSub moved to the new connection');
      return;
    }
    this.#armWatchdog(timeoutMs);
    this.#subscribeAll(sock, sessionId).catch((e) => {
      this.#log.error('EventSub subscribing failed', { error: errName(e) });
      if (this.#current === sock && this.#running) this.#scheduleReconnect('error');
    });
  }

  #onReconnect(payload: Record<string, unknown>): void {
    const session = isObj(payload.session) ? payload.session : {};
    const url = session.reconnect_url;
    if (typeof url !== 'string' || url === '') {
      this.#warnOnce('reconnect', 'EventSub reconnect ignored (no URL)');
      return;
    }
    if (this.#pending) return;
    try {
      const sock = this.#connect(url);
      this.#pending = sock;
      this.#attach(sock);
    } catch (e) {
      this.#log.error('EventSub reconnect failed', { error: errName(e) });
    }
  }

  #onNotification(meta: Record<string, unknown>, payload: Record<string, unknown>): void {
    const type = safeLabel(meta.subscription_type);
    const broadcasterId = this.#auth.userId;
    const messageId = meta.message_id;
    const timestamp = typeof meta.message_timestamp === 'string' ? new Date(meta.message_timestamp) : null;
    const chatOnly = TWITCH_CHAT_TYPES.has(type);
    if (this.#chat && (chatOnly || type === 'channel.chat.message')) {
      try {
        this.#chat(type, payload.event);
      } catch (e) {
        this.#log.error('Chat handling failed', { type, error: errName(e) });
      }
    }
    // Chat-only types never feed the credits and are not "unknown" either.
    if (chatOnly) return;
    const event =
      broadcasterId && typeof messageId === 'string' && timestamp && type !== 'invalid'
        ? normalize(type, payload.event, { messageId, timestamp }, broadcasterId)
        : null;
    if (!event) {
      this.#warnOnce('ignored:' + type, 'EventSub notification ignored (unknown type or unexpected payload)', { type });
      return;
    }
    try {
      this.#ingest.handle(event, this.#now());
    } catch (e) {
      this.#log.error('Ingest failed for an EventSub notification', { type, error: errName(e) });
    }
  }

  async #subscribeAll(sock: SocketLike, sessionId: string): Promise<void> {
    let active = 0;
    for (const sub of SUBSCRIPTIONS) {
      const result = await this.#createSubscription(sub, sessionId);
      if (this.#current !== sock || !this.#running) return;
      if (result === 'ok') {
        active++;
        continue;
      }
      // One refused type must not stop the others from collecting events.
      if (result === 'permanent') continue;
      if (result === 'rejected') {
        this.#log.error('Twitch rejected the token twice; open /auth/twitch to log in again');
        this.#halt('needs_login');
      } else if (this.#auth.state === 'needs_login' || this.#auth.state === 'not_configured') {
        this.#halt(this.#auth.state);
      } else {
        this.#scheduleReconnect('error');
      }
      return;
    }
    if (active === 0) {
      this.#log.error('Twitch refused every EventSub subscription; no events are collected');
      this.#halt('error');
      return;
    }
    this.#backoffMs = INITIAL_BACKOFF_MS;
    this.#status.twitchLogin = this.#auth.login;
    this.#status.twitch = 'connected';
    this.#log.info('EventSub connected', { subscriptions: active, of: SUBSCRIPTIONS.length });
    await this.#reconcileLive(sock);
  }

  /**
   * stream.online/offline may have been missed (app started mid-stream, offline while disconnected):
   * ask Helix whether the channel is live and let ingest reconcile. Failures are logged and ignored.
   */
  async #reconcileLive(sock: SocketLike): Promise<void> {
    const broadcasterId = this.#auth.userId;
    const clientId = this.#auth.clientId;
    if (!broadcasterId || !clientId) return;
    let live: Date | null;
    try {
      const token = await this.#auth.accessToken();
      const res = await this.#fetch(`${this.#config.helixUrl}/streams?user_id=${encodeURIComponent(broadcasterId)}`, {
        headers: { authorization: `Bearer ${token}`, 'client-id': clientId },
      });
      if (!res.ok) {
        this.#log.warn('Stream status check failed; sessions not reconciled', { status: res.status });
        return;
      }
      live = parseLive(await res.json());
    } catch (e) {
      this.#log.warn('Stream status check failed; sessions not reconciled', { error: errName(e) });
      return;
    }
    if (this.#current !== sock || !this.#running) return;
    try {
      const result = this.#ingest.reconcile(live, this.#now());
      if (result !== 'unchanged') this.#log.info('Stream session reconciled with Twitch', { result });
    } catch (e) {
      this.#log.error('Stream session reconcile failed', { error: errName(e) });
    }
  }

  async #createSubscription(sub: (typeof SUBSCRIPTIONS)[number], sessionId: string): Promise<SubResult> {
    const broadcasterId = this.#auth.userId;
    const clientId = this.#auth.clientId;
    if (!broadcasterId || !clientId) return 'auth';
    const body = JSON.stringify({
      type: sub.type,
      version: sub.version,
      condition: sub.condition(broadcasterId),
      transport: { method: 'websocket', session_id: sessionId },
    });
    for (let attempt = 0; attempt < 2; attempt++) {
      let token: string;
      try {
        token = await this.#auth.accessToken();
      } catch {
        return 'auth';
      }
      let res: Response;
      try {
        res = await this.#fetch(`${this.#config.helixUrl}/eventsub/subscriptions`, {
          method: 'POST',
          headers: { authorization: `Bearer ${token}`, 'client-id': clientId, 'content-type': 'application/json' },
          body,
        });
      } catch (e) {
        this.#log.warn('EventSub subscription request failed: network error', { type: sub.type, error: errName(e) });
        return 'failed';
      }
      if (res.status === 401) {
        if (attempt === 1) return 'rejected';
        let refreshed = false;
        try {
          refreshed = await this.#auth.refresh();
        } catch (e) {
          this.#log.error('Twitch token refresh threw', { error: errName(e) });
          return 'failed';
        }
        if (refreshed) continue;
        return 'auth';
      }
      if (res.ok || res.status === 409) return 'ok';
      if (PERMANENT_STATUSES.has(res.status)) {
        this.#warnOnce('refused:' + sub.type, 'EventSub subscription was not accepted; this type stays off', {
          type: sub.type,
          status: res.status,
        });
        return 'permanent';
      }
      this.#log.warn('EventSub subscription was not accepted', { type: sub.type, status: res.status });
      return 'failed';
    }
    return 'rejected';
  }
}
