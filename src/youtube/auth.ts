import { randomBytes } from 'node:crypto';
import type { Config } from '../config.ts';
import type { Logger } from '../log.ts';
import { AuthError } from '../twitch/auth.ts';
import type { SecretStore } from '../twitch/secrets.ts';
import type { YouTubeSecrets } from './secrets.ts';

export const YOUTUBE_SCOPE = 'https://www.googleapis.com/auth/youtube.readonly';
export const YOUTUBE_REDIRECT_URI = 'http://localhost:4790/auth/youtube/callback';

export type YouTubeAuthState = 'not_configured' | 'needs_login' | 'ok' | 'error';

export interface YouTubeAuthDeps {
  secrets: SecretStore<YouTubeSecrets>;
  fetch: typeof fetch;
  log: Logger;
  config: Config;
  now?: () => Date;
}

const STATE_TTL_MS = 10 * 60 * 1000;
const REFRESH_MARGIN_MS = 60 * 1000;
const FALLBACK_CHANNEL = 'je YouTube-kanaal';
// Google access tokens last an hour; assume that when a response leaves expires_in out.
const DEFAULT_EXPIRES_IN_S = 3600;

class TransientError extends Error {
  constructor(status: number) {
    super(`Google answered HTTP ${status}`);
    this.name = 'TransientError';
  }
}

interface TokenResult {
  accessToken: string;
  refreshToken?: string;
  expiresIn: number;
}

// Log lines carry only error names and HTTP statuses, never bodies, tokens, codes or the client secret.
function errName(e: unknown): string {
  return e instanceof Error ? e.name : 'Error';
}

export class YouTubeAuth {
  state: YouTubeAuthState = 'not_configured';

  private readonly deps: YouTubeAuthDeps;
  private readonly now: () => Date;
  private secrets: YouTubeSecrets | null = null;
  private accessTokenValue: string | null = null;
  private expiresAtMs = 0;
  private readonly pendingStates = new Map<string, number>();
  private refreshing: Promise<boolean> | null = null;

  constructor(deps: YouTubeAuthDeps) {
    this.deps = deps;
    this.now = deps.now ?? (() => new Date());
  }

  async init(): Promise<YouTubeAuthState> {
    try {
      this.secrets = await this.deps.secrets.load();
    } catch (e) {
      this.secrets = null;
      this.state = 'error';
      this.deps.log.error('YouTube youtube.bin cannot be read; run "npm run setup:youtube" again', { error: errName(e) });
      return this.state;
    }
    const s = this.secrets;
    if (!s || !s.clientId || !s.clientSecret) this.state = 'not_configured';
    else this.state = s.refreshToken ? 'ok' : 'needs_login';
    return this.state;
  }

  /**
   * Re-reads youtube.bin, so `npm run setup:youtube` while the app runs takes effect at the next login.
   * A changed client or refresh token drops the access token that belonged to the old one.
   */
  async reload(): Promise<YouTubeAuthState> {
    // A refresh still running for the old file would otherwise land after the reload and win.
    if (this.refreshing) await this.refreshing;
    const before = this.secrets;
    const state = await this.init();
    const after = this.secrets;
    const same =
      !!before &&
      !!after &&
      before.clientId === after.clientId &&
      before.clientSecret === after.clientSecret &&
      before.refreshToken === after.refreshToken;
    if (!same) {
      this.accessTokenValue = null;
      this.expiresAtMs = 0;
    }
    return state;
  }

  loginUrl(): string {
    const s = this.secrets;
    if (!s || !s.clientId || !s.clientSecret) throw new AuthError('YouTube is not configured');
    const nowMs = this.now().getTime();
    for (const [k, exp] of this.pendingStates) if (exp <= nowMs) this.pendingStates.delete(k);
    const state = randomBytes(32).toString('hex');
    this.pendingStates.set(state, nowMs + STATE_TTL_MS);
    const q = new URLSearchParams({
      client_id: s.clientId,
      redirect_uri: YOUTUBE_REDIRECT_URI,
      response_type: 'code',
      scope: YOUTUBE_SCOPE,
      access_type: 'offline',
      prompt: 'consent',
      state,
    });
    return `${this.deps.config.googleOauthUrl}?${q.toString()}`;
  }

  async handleCallback(params: URLSearchParams): Promise<{ ok: true; channel: string } | { ok: false; reason: string }> {
    const log = this.deps.log;
    const state = params.get('state');
    const expires = state ? this.pendingStates.get(state) : undefined;
    if (state) this.pendingStates.delete(state);
    if (expires === undefined || expires <= this.now().getTime()) {
      log.warn('YouTube callback rejected: unknown or expired state');
      return { ok: false, reason: 'Ongeldige of verlopen inlogpoging. Probeer opnieuw in te loggen.' };
    }
    if (params.get('error')) {
      log.warn('YouTube login was denied or failed');
      return { ok: false, reason: 'Inloggen bij YouTube is geannuleerd of mislukt.' };
    }
    const code = params.get('code');
    const s = this.secrets;
    if (!code || !s) return { ok: false, reason: 'Google gaf geen toestemmingscode terug.' };

    let tokens: TokenResult | null;
    let channel: string;
    try {
      tokens = await this.requestToken(
        new URLSearchParams({
          client_id: s.clientId,
          client_secret: s.clientSecret,
          code,
          grant_type: 'authorization_code',
          redirect_uri: YOUTUBE_REDIRECT_URI,
        }),
      );
      if (!tokens) {
        log.warn('YouTube login failed: code exchange was rejected');
        return { ok: false, reason: 'Google weigerde de inlogpoging.' };
      }
      if (!tokens.refreshToken) {
        log.warn('YouTube login failed: Google returned no refresh token');
        return {
          ok: false,
          reason: 'Google gaf geen vernieuwingstoken terug. Probeer opnieuw in te loggen en geef alle gevraagde rechten.',
        };
      }
      channel = await this.fetchChannelTitle(tokens.accessToken);
    } catch (e) {
      log.error('YouTube login failed: network error', { error: errName(e) });
      return { ok: false, reason: 'Kan Google niet bereiken. Probeer het later opnieuw.' };
    }

    this.secrets = { ...s, refreshToken: tokens.refreshToken, channelTitle: channel };
    this.accessTokenValue = tokens.accessToken;
    this.expiresAtMs = this.now().getTime() + tokens.expiresIn * 1000;
    await this.persist();
    this.state = 'ok';
    log.info('YouTube login succeeded');
    return { ok: true, channel };
  }

  async accessToken(): Promise<string> {
    const needsRefresh =
      (this.state === 'ok' || this.state === 'error') &&
      !!this.secrets?.refreshToken &&
      (!this.accessTokenValue || this.expiresAtMs - this.now().getTime() < REFRESH_MARGIN_MS);
    if (needsRefresh) await this.refresh();
    const token = this.accessTokenValue;
    if (this.state !== 'ok' || !token) throw new AuthError(`No valid YouTube token (state: ${this.state})`);
    return token;
  }

  /** The API answered 401 for the current access token: drop it, so the next accessToken() refreshes. */
  invalidate(): void {
    this.accessTokenValue = null;
    this.expiresAtMs = 0;
  }

  private refresh(): Promise<boolean> {
    this.refreshing ??= this.doRefresh().finally(() => {
      this.refreshing = null;
    });
    return this.refreshing;
  }

  private async doRefresh(): Promise<boolean> {
    const s = this.secrets;
    if (!s || !s.refreshToken) {
      this.state = 'needs_login';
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
      this.deps.log.error('YouTube token refresh failed: network error', { error: errName(e) });
      this.state = 'error';
      return false;
    }
    if (!tokens) {
      const { refreshToken: _r, ...rest } = s;
      this.secrets = rest;
      this.accessTokenValue = null;
      await this.persist();
      this.state = 'needs_login';
      this.deps.log.error('YouTube login expired; open /auth/youtube to log in again');
      return false;
    }
    this.accessTokenValue = tokens.accessToken;
    this.expiresAtMs = this.now().getTime() + tokens.expiresIn * 1000;
    // Google normally keeps the same refresh token; store a new one if it sends one.
    if (tokens.refreshToken && tokens.refreshToken !== s.refreshToken) {
      this.secrets = { ...s, refreshToken: tokens.refreshToken };
      await this.persist();
    }
    this.state = 'ok';
    return true;
  }

  /** A failed save keeps the tokens in memory; it must not break a working session. */
  private async persist(): Promise<void> {
    if (!this.secrets) return;
    try {
      await this.deps.secrets.save(this.secrets);
    } catch (e) {
      this.deps.log.warn('YouTube secrets could not be saved', { error: errName(e) });
    }
  }

  /** POST to the token endpoint; null when Google rejects the request (400/401). Throws on network or 5xx errors. */
  private async requestToken(body: URLSearchParams): Promise<TokenResult | null> {
    const res = await this.deps.fetch(this.deps.config.googleTokenUrl, {
      method: 'POST',
      headers: { 'content-type': 'application/x-www-form-urlencoded' },
      body: body.toString(),
    });
    if (!res.ok) {
      if (res.status === 400 || res.status === 401) return null; // callers log the consequence once
      this.deps.log.warn('YouTube token request failed', { status: res.status });
      throw new TransientError(res.status);
    }
    const j = (await res.json()) as { access_token?: string; refresh_token?: string; expires_in?: number };
    if (!j.access_token) return null;
    const expiresIn = typeof j.expires_in === 'number' && j.expires_in > 0 ? j.expires_in : DEFAULT_EXPIRES_IN_S;
    return { accessToken: j.access_token, refreshToken: j.refresh_token, expiresIn };
  }

  /** The channel name is cosmetic: any failure here falls back to a generic name instead of failing the login. */
  private async fetchChannelTitle(token: string): Promise<string> {
    try {
      const res = await this.deps.fetch(`${this.deps.config.youtubeApiUrl}/channels?part=snippet&mine=true`, {
        headers: { authorization: `Bearer ${token}` },
      });
      if (!res.ok) {
        this.deps.log.warn('YouTube channel lookup failed', { status: res.status });
        return FALLBACK_CHANNEL;
      }
      const j = (await res.json()) as { items?: Array<{ snippet?: { title?: string } }> };
      return j.items?.[0]?.snippet?.title || FALLBACK_CHANNEL;
    } catch (e) {
      this.deps.log.warn('YouTube channel lookup failed', { error: errName(e) });
      return FALLBACK_CHANNEL;
    }
  }
}
