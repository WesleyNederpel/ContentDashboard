import { getMe, DonoLinkError, type DonoLinkMe } from './client.ts';
import type { Logger } from '../log.ts';
import type { SecretStore } from '../twitch/secrets.ts';
import type { Store } from '../db/store.ts';
import { WATERMARK_KEY } from './poller.ts';

export interface DonoLinkSecrets {
  key: string;
  username: string;
  displayName: string;
  keyPrefix: string;
  expiresAt: string | null;
}

export type DonoLinkState =
  | 'not_configured'
  | 'checking'
  | 'connected'
  | 'expiring'
  | 'missing_scopes'
  | 'invalid_key'
  | 'error';

export interface DonoLinkInfo {
  name: string | null;
  keyPrefix: string | null;
  expiresAt: string | null;
  daysLeft: number | null;
  missingScopes: string[];
}

export type SaveResult = { ok: true } | { ok: false; status: 400 | 502; error: string };

export const REQUIRED_SCOPES = ['activity:read', 'donations:read'] as const;

const EXPIRY_WARN_DAYS = 14;
const DAY_MS = 86_400_000;
const KEY_MIN = 12;
const KEY_MAX = 200;
/** A /me check that stalls must not hold a save (or the hourly recheck) open. */
const ME_TIMEOUT_MS = 10_000;

interface Deps {
  secrets: SecretStore<DonoLinkSecrets>;
  /** Where the poller keeps its watermark; a new koppeling resets it so older donations are never imported. */
  state: Pick<Store, 'setState'>;
  fetch: typeof fetch;
  apiUrl: string;
  log: Logger;
  now: () => Date;
  removeFile: () => Promise<void>;
}

function missingFrom(scopes: string[]): string[] {
  return REQUIRED_SCOPES.filter((s) => !scopes.includes(s));
}

function toSecrets(key: string, me: DonoLinkMe): DonoLinkSecrets {
  return {
    key,
    username: me.username,
    displayName: me.displayName,
    keyPrefix: me.keyPrefix,
    expiresAt: me.expiresAt ? me.expiresAt.toISOString() : null,
  };
}

/** Holds the DonoLink key (encrypted at rest) and the link status shown in the panel. The key never reaches logs or error strings. */
export class DonoLinkLink {
  private readonly deps: Deps;
  private current: DonoLinkSecrets | null = null;
  private _state: DonoLinkState = 'not_configured';
  private missingScopes: string[] = [];
  // Bumped on every state-replacing action so a slow /me answer cannot overwrite a newer outcome.
  private generation = 0;
  // Saves and removals run one after another so a late refresh can never re-create a removed file.
  private chain: Promise<unknown> = Promise.resolve();

  private serial<T>(fn: () => Promise<T>): Promise<T> {
    const run = this.chain.then(fn, fn);
    this.chain = run.catch(() => {});
    return run;
  }

  constructor(deps: Deps) {
    this.deps = deps;
  }

  get state(): DonoLinkState {
    return this._state;
  }

  get info(): DonoLinkInfo {
    const c = this.current;
    if (!c) return { name: null, keyPrefix: null, expiresAt: null, daysLeft: null, missingScopes: [...this.missingScopes] };
    return {
      name: c.displayName.trim() !== '' ? c.displayName : c.username.trim() !== '' ? c.username : null,
      keyPrefix: c.keyPrefix !== '' ? `${c.keyPrefix}…` : null,
      expiresAt: c.expiresAt,
      daysLeft: this.daysLeft(),
      missingScopes: [...this.missingScopes],
    };
  }

  /** The stored key while state is connected, expiring or error; null otherwise. */
  get key(): string | null {
    if (!this.current) return null;
    return this._state === 'connected' || this._state === 'expiring' || this._state === 'error' ? this.current.key : null;
  }

  async init(): Promise<void> {
    const gen = ++this.generation;
    let loaded: DonoLinkSecrets | null;
    try {
      loaded = await this.deps.secrets.load();
    } catch {
      this.deps.log.warn('donolink: secrets unreadable');
      this.current = null;
      this._state = 'error';
      return;
    }
    if (gen !== this.generation) return;
    if (!loaded || typeof loaded.key !== 'string' || loaded.key === '') {
      this._state = 'not_configured';
      return;
    }
    const str = (v: unknown): string => (typeof v === 'string' ? v : '');
    this.current = {
      key: loaded.key,
      username: str(loaded.username),
      displayName: str(loaded.displayName),
      keyPrefix: str(loaded.keyPrefix),
      expiresAt: typeof loaded.expiresAt === 'string' ? loaded.expiresAt : null,
    };
    this.missingScopes = [];
    this._state = 'checking';
    await this.check(loaded.key, gen);
  }

  async saveKey(input: string): Promise<SaveResult> {
    const key = input.trim();
    if (!key.startsWith('dl_') || key.length < KEY_MIN || key.length > KEY_MAX) {
      return { ok: false, status: 400, error: 'Dit lijkt geen DonoLink-sleutel.' };
    }
    let me: DonoLinkMe;
    try {
      me = await getMe(this.meClient(), key);
    } catch (e) {
      const kind = e instanceof DonoLinkError ? e.kind : 'network';
      this.deps.log.warn('donolink: key check failed', { kind });
      if (kind === 'auth') return { ok: false, status: 400, error: 'Sleutel ongeldig of verlopen.' };
      if (kind === 'scope') return { ok: false, status: 400, error: `Sleutel mist rechten: ${REQUIRED_SCOPES.join(', ')}` };
      return { ok: false, status: 502, error: 'DonoLink niet bereikbaar. Probeer het later opnieuw.' };
    }
    const missing = missingFrom(me.scopes);
    if (missing.length > 0) {
      return { ok: false, status: 400, error: `Sleutel mist rechten: ${missing.join(', ')}` };
    }
    const secrets = toSecrets(key, me);
    try {
      await this.serial(() => this.deps.secrets.save(secrets));
    } catch {
      this.deps.log.warn('donolink: could not store key');
      return { ok: false, status: 502, error: 'Sleutel kon niet worden opgeslagen.' };
    }
    this.generation++;
    // A new koppeling (no key before, also after a removal): only donations from now on count. Replacing a key keeps it.
    if (this.current === null) this.deps.state.setState(WATERMARK_KEY, this.deps.now().toISOString());
    this.current = secrets;
    this.missingScopes = [];
    this._state = this.okState();
    this.deps.log.info('donolink: key saved');
    return { ok: true };
  }

  async removeKey(): Promise<void> {
    this.generation++;
    try {
      await this.serial(() => this.deps.removeFile());
    } catch {
      this.deps.log.warn('donolink: could not remove secrets file');
    }
    this.current = null;
    this.missingScopes = [];
    this._state = 'not_configured';
    this.deps.log.info('donolink: key removed');
  }

  /** /me again; used hourly and after an 'auth'/'scope' error while polling. Never throws. */
  async recheck(): Promise<void> {
    if (!this.current) return;
    const gen = ++this.generation;
    await this.check(this.current.key, gen);
  }

  /** Called by the poller: 'auth' → invalid_key, 'scope' → missing_scopes, others → error; success → connected/expiring. */
  report(result: 'ok' | DonoLinkError): void {
    if (this._state === 'not_configured' || !this.current) return;
    if (result === 'ok') {
      this.missingScopes = [];
      this._state = this.okState();
      return;
    }
    if (result.kind === 'auth') {
      this._state = 'invalid_key';
    } else if (result.kind === 'scope') {
      if (this.missingScopes.length === 0) this.missingScopes = ['donations:read'];
      this._state = 'missing_scopes';
    } else {
      this._state = 'error';
    }
  }

  private async check(key: string, gen: number): Promise<void> {
    let me: DonoLinkMe;
    try {
      me = await getMe(this.meClient(), key);
    } catch (e) {
      if (gen !== this.generation) return;
      const kind = e instanceof DonoLinkError ? e.kind : 'network';
      this.deps.log.warn('donolink: check failed', { kind });
      if (kind === 'auth') {
        this._state = 'invalid_key';
      } else if (kind === 'scope') {
        this.missingScopes = [...REQUIRED_SCOPES];
        this._state = 'missing_scopes';
      } else {
        this._state = 'error';
      }
      return;
    }
    if (gen !== this.generation) return;
    const fresh = toSecrets(key, me);
    const changed = JSON.stringify(fresh) !== JSON.stringify(this.current);
    this.current = fresh;
    const missing = missingFrom(me.scopes);
    if (missing.length > 0) {
      this.missingScopes = missing;
      this._state = 'missing_scopes';
    } else {
      this.missingScopes = [];
      this._state = this.okState();
    }
    if (changed) {
      try {
        await this.serial(async () => {
          // A removal or newer save may have happened while this waited in line.
          if (gen === this.generation) await this.deps.secrets.save(fresh);
        });
      } catch {
        this.deps.log.warn('donolink: could not refresh stored key details');
      }
    }
  }

  private meClient() {
    return { fetch: this.deps.fetch, apiUrl: this.deps.apiUrl, signal: AbortSignal.timeout(ME_TIMEOUT_MS) };
  }

  private daysLeft(): number | null {
    const exp = this.current?.expiresAt;
    if (!exp) return null;
    const t = new Date(exp).getTime();
    if (Number.isNaN(t)) return null;
    return Math.max(0, Math.floor((t - this.deps.now().getTime()) / DAY_MS));
  }

  private okState(): 'connected' | 'expiring' {
    const exp = this.current?.expiresAt;
    if (!exp) return 'connected';
    const t = new Date(exp).getTime();
    if (Number.isNaN(t)) return 'connected';
    return t - this.deps.now().getTime() <= EXPIRY_WARN_DAYS * DAY_MS ? 'expiring' : 'connected';
  }
}
