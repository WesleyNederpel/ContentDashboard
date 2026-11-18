import type { Logger } from '../log.ts';
import type { TwitchAuth } from '../twitch/auth.ts';
import type { ChatBadge } from './types.ts';
import type { BadgeResolver } from './twitch.ts';

const CDN_PREFIX = 'https://static-cdn.jtvnw.net/';

type BadgeMap = Map<string, ChatBadge>;

export interface BadgeCacheDeps {
  auth: Pick<TwitchAuth, 'accessToken' | 'clientId' | 'userId'>;
  fetch: typeof fetch;
  log: Logger;
  helixUrl: string;
}

const key = (setId: string, id: string) => `${setId}/${id}`;

function parse(body: unknown): BadgeMap | null {
  const data = (body as { data?: unknown } | null)?.data;
  if (!Array.isArray(data)) return null;
  const out: BadgeMap = new Map();
  for (const set of data) {
    const setId = set?.set_id;
    if (typeof setId !== 'string' || !Array.isArray(set.versions)) continue;
    for (const v of set.versions) {
      if (typeof v?.id !== 'string' || typeof v.image_url_4x !== 'string' || typeof v.title !== 'string') continue;
      if (!v.image_url_4x.startsWith(CDN_PREFIX)) continue;
      out.set(key(setId, v.id), { url: v.image_url_4x, title: v.title });
    }
  }
  return out;
}

export class BadgeCache {
  private readonly deps: BadgeCacheDeps;
  private global: BadgeMap = new Map();
  private channel: BadgeMap = new Map();

  constructor(deps: BadgeCacheDeps) {
    this.deps = deps;
  }

  /** Never throws: a failed source keeps its previous data and logs one warn. */
  async load(): Promise<void> {
    const { auth, log, helixUrl } = this.deps;
    const { clientId, userId } = auth;
    if (!clientId || !userId) {
      log.warn('badges: twitch not configured');
      return;
    }
    let token: string;
    try {
      token = await auth.accessToken();
    } catch (e) {
      log.warn('badges: no access token', { error: e instanceof Error ? e.name : 'unknown' });
      return;
    }
    const headers = { authorization: `Bearer ${token}`, 'client-id': clientId };
    const [g, c] = await Promise.all([
      this.fetchSet(`${helixUrl}/chat/badges/global`, headers, 'global'),
      this.fetchSet(`${helixUrl}/chat/badges?broadcaster_id=${encodeURIComponent(userId)}`, headers, 'channel'),
    ]);
    if (g) this.global = g;
    if (c) this.channel = c;
  }

  private async fetchSet(url: string, headers: Record<string, string>, which: string): Promise<BadgeMap | null> {
    try {
      const res = await this.deps.fetch(url, { headers });
      if (!res.ok) {
        this.deps.log.warn('badges: fetch failed', { set: which, status: res.status });
        return null;
      }
      const parsed = parse(await res.json());
      if (!parsed) this.deps.log.warn('badges: malformed response', { set: which });
      return parsed;
    } catch (e) {
      this.deps.log.warn('badges: fetch failed', { set: which, error: e instanceof Error ? e.name : 'unknown' });
      return null;
    }
  }

  resolve: BadgeResolver = (setId, id) => {
    const k = key(setId, id);
    return this.channel.get(k) ?? this.global.get(k) ?? null;
  };
}
