import { randomBytes } from 'node:crypto';
import type { Logger } from '../log.ts';
import type { SecretStore, TwitchSecrets } from './secrets.ts';

export const SCOPES = ['user:read:chat', 'channel:read:subscriptions', 'bits:read'] as const;
/** Requested at login but not required: a token without them stays valid (state ok). */
export const OPTIONAL_SCOPES = ['moderator:read:followers'] as const;
export const REDIRECT_URI = 'http://localhost:4790/auth/twitch/callback';

export type AuthState = 'not_configured' | 'needs_login' | 'ok' | 'error';

export class AuthError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AuthError';
  }
}

class TransientError extends Error {
  constructor(status: number) {
    super(`Twitch answered HTTP ${status}`);
    this.name = 'TransientError';
  }
}

export interface TwitchAuthDeps {
  secrets: SecretStore;
  fetch: typeof fetch;
  log: Logger;
  oauthUrl: string;
  now?: () => Date;
  setInterval?: typeof setInterval;
  clearInterval?: typeof clearInterval;
}

interface ValidateResult {
  login: string;
  userId: string;
  scopes: string[];
  expiresIn: number;
}

interface TokenResult {
  accessToken: string;
  refreshToken: string;
  expiresIn: number;
}

const STATE_TTL_MS = 10 * 60 * 1000;
const REFRESH_MARGIN_S = 300;
const VALIDATE_EVERY_MS = 60 * 60 * 1000;
const LOAD_RETRY_MS = 5 * 60 * 1000;

// Log lines carry only error names and HTTP statuses, never bodies, tokens or secrets.
function errName(e: unknown): string {
  return e instanceof Error ? e.name : 'Error';
}

export class TwitchAuth {
  state: AuthState = 'not_configured';
  userId: string | null = null;
  login: string | null = null;
  clientId: string | null = null;
  /** Scopes of the current token; [] before validation. */
  scopes: string[] = [];
  /** secrets.bin exists but cannot be decrypted or parsed; the load is retried every 5 minutes. */
  secretsUnreadable = false;
  /** True until init() has finished; the state is not meaningful yet. */
  starting = true;
  /** Called once when an unreadable secrets.bin could be loaded after all (the app starts EventSub here). */
  onRecovered: (() => void) | null = null;

  private readonly deps: TwitchAuthDeps;
  private readonly now: () => Date;
  private secrets: TwitchSecrets | null = null;
  private expiresAtMs = 0;
  private readonly pendingStates = new Map<string, number>();
  private refreshing: Promise<boolean> | null = null;

  constructor(deps: TwitchAuthDeps) {
    this.deps = deps;
    this.now = deps.now ?? (() => new Date());
  }

  async init(): Promise<AuthState> {
    try {
      return await this.initOnce();
    } finally {
      this.starting = false;
    }
  }

  private async initOnce(): Promise<AuthState> {
    try {
      this.secrets = await this.deps.secrets.load();
    } catch (e) {
      this.secretsUnreadable = true;
      this.clientId = null;
      this.state = 'error';
      this.deps.log.error(
        'Twitch secrets.bin cannot be read; run "npm run setup:twitch" again. Retrying every 5 minutes.',
        { error: errName(e) },
      );
      this.startLoadRetry();
      return this.state;
    }
    return this.applyLoaded();
  }

  private async applyLoaded(): Promise<AuthState> {
    const s = this.secrets;
    if (!s || !s.clientId || !s.clientSecret) {
      this.clientId = null;
      this.state = 'not_configured';
      return this.state;
    }
    this.clientId = s.clientId;
    this.userId = s.userId ?? null;
    this.login = s.login ?? null;
    if (!s.accessToken || !s.refreshToken) {
      this.state = 'needs_login';
      return this.state;
    }
    await this.validateAndRefresh();
    return this.state;
  }

  /** The app keeps running (the overlay must stay available); a later load continues the normal init. */
  private startLoadRetry(): void {
    const set = this.deps.setInterval ?? setInterval;
    const clear = this.deps.clearInterval ?? clearInterval;
    let busy = false;
    const timer = set(() => {
      if (busy) return;
      busy = true;
      void this.retryLoad(() => clear(timer)).finally(() => {
        busy = false;
      });
    }, LOAD_RETRY_MS);
    timer.unref?.();
  }

  private async retryLoad(stopRetry: () => void): Promise<void> {
    let secrets: TwitchSecrets | null;
    try {
      secrets = await this.deps.secrets.load();
    } catch {
      return; // already logged once at startup
    }
    stopRetry();
    this.secrets = secrets;
    this.secretsUnreadable = false;
    this.deps.log.info('Twitch secrets.bin could be read after all');
    try {
      await this.applyLoaded();
      this.onRecovered?.();
    } catch (e) {
      this.deps.log.error('Twitch start after reading secrets.bin failed', { error: errName(e) });
    }
  }

  loginUrl(): string {
    if (!this.clientId) throw new AuthError('Twitch is not configured');
    const nowMs = this.now().getTime();
    for (const [k, exp] of this.pendingStates) if (exp <= nowMs) this.pendingStates.delete(k);
    const state = randomBytes(32).toString('hex');
    this.pendingStates.set(state, nowMs + STATE_TTL_MS);
    const q = new URLSearchParams({
      client_id: this.clientId,
      redirect_uri: REDIRECT_URI,
      response_type: 'code',
      scope: [...SCOPES, ...OPTIONAL_SCOPES].join(' '),
      state,
      force_verify: 'true',
    });
    return `${this.deps.oauthUrl}/authorize?${q.toString()}`;
  }

  async handleCallback(params: URLSearchParams): Promise<{ ok: true; login: string } | { ok: false; reason: string }> {
    const state = params.get('state');
    const expires = state ? this.pendingStates.get(state) : undefined;
    if (state) this.pendingStates.delete(state);
    if (expires === undefined || expires <= this.now().getTime()) {
      this.deps.log.warn('Twitch callback rejected: unknown or expired state');
      return { ok: false, reason: 'Ongeldige of verlopen inlogpoging. Probeer opnieuw in te loggen.' };
    }
    if (params.get('error')) {
      this.deps.log.warn('Twitch login was denied or failed');
      return { ok: false, reason: 'Inloggen bij Twitch is geannuleerd of mislukt.' };
    }
    const code = params.get('code');
    const s = this.secrets;
    if (!code || !s) return { ok: false, reason: 'Twitch gaf geen toestemmingscode terug.' };

    let tokens: TokenResult | null;
    let info: ValidateResult | null;
    try {
      tokens = await this.requestToken(
        new URLSearchParams({
          client_id: s.clientId,
          client_secret: s.clientSecret,
          code,
          grant_type: 'authorization_code',
          redirect_uri: REDIRECT_URI,
        }),
      );
      info = tokens ? await this.validate(tokens.accessToken) : null;
    } catch (e) {
      this.deps.log.error('Twitch login failed: network error', { error: errName(e) });
      return { ok: false, reason: 'Kan Twitch niet bereiken. Probeer het later opnieuw.' };
    }
    if (!tokens || !info) {
      this.deps.log.warn('Twitch login failed: code exchange or validation was rejected');
      return { ok: false, reason: 'Twitch weigerde de inlogpoging.' };
    }
    const missing = SCOPES.filter((sc) => !info.scopes.includes(sc));
    if (missing.length > 0) {
      this.deps.log.warn('Twitch login rejected: missing scopes', { missing });
      return { ok: false, reason: `Ontbrekende rechten: ${missing.join(', ')}.` };
    }

    this.secrets = {
      ...s,
      accessToken: tokens.accessToken,
      refreshToken: tokens.refreshToken,
      userId: info.userId,
      login: info.login,
    };
    this.expiresAtMs = this.now().getTime() + info.expiresIn * 1000;
    await this.persist();
    this.userId = info.userId;
    this.login = info.login;
    this.scopes = info.scopes;
    this.state = 'ok';
    this.deps.log.info('Twitch login succeeded', { login: info.login });
    return { ok: true, login: info.login };
  }

  async accessToken(): Promise<string> {
    if (this.state === 'error' && this.secrets?.accessToken) {
      await this.validateAndRefresh();
    } else if (this.state === 'ok' && this.expiresAtMs - this.now().getTime() < REFRESH_MARGIN_S * 1000) {
      await this.refresh();
    }
    const token = this.secrets?.accessToken;
    if (this.state !== 'ok' || !token) throw new AuthError(`No valid Twitch token (state: ${this.state})`);
    return token;
  }

  refresh(): Promise<boolean> {
    this.refreshing ??= this.doRefresh().finally(() => {
      this.refreshing = null;
    });
    return this.refreshing;
  }

  startHourlyValidation(): () => void {
    const set = this.deps.setInterval ?? setInterval;
    const clear = this.deps.clearInterval ?? clearInterval;
    const timer = set(() => {
      if (this.state === 'ok' || this.state === 'error') {
        this.validateAndRefresh().catch((e) => {
          this.deps.log.error('Twitch hourly validation failed', { error: errName(e) });
        });
      }
    }, VALIDATE_EVERY_MS);
    timer.unref?.();
    return () => clear(timer);
  }

  private async doRefresh(): Promise<boolean> {
    const s = this.secrets;
    if (!s || !s.refreshToken) {
      this.markNeedsLogin('no refresh token');
      return false;
    }
    let tokens: TokenResult | null;
    try {
      tokens = await this.requestToken(
        new URLSearchParams({
          client_id: s.clientId,
          client_secret: s.clientSecret,
          grant_type: 'refresh_token',
          refresh_token: s.refreshToken,
        }),
      );
    } catch (e) {
      this.deps.log.error('Twitch token refresh failed: network error', { error: errName(e) });
      this.state = 'error';
      return false;
    }
    if (!tokens) {
      const { accessToken: _a, refreshToken: _r, ...rest } = s;
      this.secrets = rest;
      await this.deps.secrets.save(this.secrets).catch((e) => {
        this.deps.log.warn('Twitch secrets could not be saved', { error: errName(e) });
      });
      this.markNeedsLogin('refresh token rejected');
      return false;
    }
    this.secrets = { ...s, accessToken: tokens.accessToken, refreshToken: tokens.refreshToken };
    this.expiresAtMs = this.now().getTime() + tokens.expiresIn * 1000;
    await this.persist();
    this.state = 'ok';
    this.deps.log.info('Twitch token refreshed');
    return true;
  }

  /** A failed save keeps the new tokens in memory; it must not break a working session. */
  private async persist(): Promise<void> {
    if (!this.secrets) return;
    try {
      await this.deps.secrets.save(this.secrets);
    } catch (e) {
      this.deps.log.warn('Twitch secrets could not be saved; tokens are kept in memory only', { error: errName(e) });
    }
  }

  private markNeedsLogin(why: string): void {
    this.state = 'needs_login';
    this.deps.log.error(`Twitch state needs_login: ${why}. Open /auth/twitch to log in again.`);
  }

  private async validateAndRefresh(): Promise<void> {
    const token = this.secrets?.accessToken;
    if (!token) return;
    let info: ValidateResult | null;
    try {
      info = await this.validate(token);
    } catch (e) {
      this.deps.log.error('Twitch token validation failed: network error', { error: errName(e) });
      this.state = 'error';
      return;
    }
    if (!info || info.expiresIn < REFRESH_MARGIN_S) {
      if (!(await this.refresh())) return;
      try {
        info = await this.validate(this.secrets?.accessToken ?? '');
      } catch (e) {
        this.deps.log.error('Twitch token validation failed: network error', { error: errName(e) });
        this.state = 'error';
        return;
      }
      if (!info) {
        this.markNeedsLogin('validation rejected after refresh');
        return;
      }
    }
    this.applyValidated(info);
  }

  private applyValidated(info: ValidateResult): void {
    this.userId = info.userId;
    this.login = info.login;
    this.scopes = info.scopes;
    this.expiresAtMs = this.now().getTime() + info.expiresIn * 1000;
    this.state = 'ok';
  }

  hasScope(scope: string): boolean {
    return this.scopes.includes(scope);
  }

  /** POST to the token endpoint; null when Twitch rejects the request. Throws on network errors. */
  private async requestToken(body: URLSearchParams): Promise<TokenResult | null> {
    const res = await this.deps.fetch(`${this.deps.oauthUrl}/token`, {
      method: 'POST',
      headers: { 'content-type': 'application/x-www-form-urlencoded' },
      body: body.toString(),
    });
    if (!res.ok) {
      this.deps.log.warn('Twitch token request failed', { status: res.status });
      if (res.status === 400 || res.status === 401) return null;
      throw new TransientError(res.status);
    }
    const j = (await res.json()) as { access_token?: string; refresh_token?: string; expires_in?: number };
    if (!j.access_token || !j.refresh_token) return null;
    return { accessToken: j.access_token, refreshToken: j.refresh_token, expiresIn: j.expires_in ?? 0 };
  }

  /** GET validate; null when the token is rejected. Throws on network errors. */
  private async validate(token: string): Promise<ValidateResult | null> {
    const res = await this.deps.fetch(`${this.deps.oauthUrl}/validate`, {
      headers: { authorization: `OAuth ${token}` },
    });
    if (!res.ok) {
      if (res.status === 401) return null;
      this.deps.log.warn('Twitch validate failed', { status: res.status });
      throw new TransientError(res.status);
    }
    const j = (await res.json()) as { login?: string; user_id?: string; scopes?: string[]; expires_in?: number };
    if (!j.login || !j.user_id) return null;
    return { login: j.login, userId: j.user_id, scopes: j.scopes ?? [], expiresIn: j.expires_in ?? 0 };
  }
}
