export type ProxyRequest = { engine: 'live' | 'clip'; method: 'GET' | 'POST' | 'PUT' | 'DELETE'; path: string; body?: unknown };
export type ProxyResponse = { ok: boolean; status: number; data: unknown; error?: string };
export type EngineRequestFn = (req: ProxyRequest) => Promise<ProxyResponse>;

export class EngineError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = 'EngineError';
    this.status = status;
  }
}

export const CLIP_BASE = 'http://localhost:8765';

/** A URL the clip engine serves media from; each part is encoded per path segment. */
export function clipMediaUrl(kind: 'previews' | 'thumb' | 'media' | 'audio', ...parts: string[]): string {
  const rest = parts.flatMap((p) => p.split('/')).map(encodeURIComponent);
  // The clip engine serves a stream's audio at /streams/<vod>/audio.
  if (kind === 'audio') return `${CLIP_BASE}/streams/${rest.join('/')}/audio`;
  return [`${CLIP_BASE}/${kind}`, ...rest].join('/');
}

type Client = {
  get<T>(path: string): Promise<T>;
  post<T>(path: string, body?: unknown): Promise<T>;
};
type LiveClient = Client & { put<T>(path: string, body?: unknown): Promise<T>; del<T>(path: string): Promise<T> };

export function createEngineClients(call: EngineRequestFn): { clip: Client; live: LiveClient; liveFetch: typeof fetch } {
  async function run<T>(engine: 'live' | 'clip', method: ProxyRequest['method'], path: string, body?: unknown): Promise<T> {
    const res = await call({ engine, method, path, body });
    if (!res.ok) throw new EngineError(res.status, res.error ?? `HTTP ${res.status}`);
    return res.data as T;
  }
  const clip: Client = {
    get: (path) => run('clip', 'GET', path),
    post: (path, body) => run('clip', 'POST', path, body),
  };
  const live: LiveClient = {
    get: (path) => run('live', 'GET', path),
    post: (path, body) => run('live', 'POST', path, body),
    put: (path, body) => run('live', 'PUT', path, body),
    del: (path) => run('live', 'DELETE', path),
  };
  const liveFetch = (async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const path = raw.replace(/^https?:\/\/[^/]+/, '');
    const method = (init?.method ?? 'GET').toUpperCase() as ProxyRequest['method'];
    let body: unknown;
    if (typeof init?.body === 'string' && init.body !== '') {
      try {
        body = JSON.parse(init.body);
      } catch {
        body = init.body;
      }
    }
    const res = await call({ engine: 'live', method, path, body });
    const status = res.status === 0 ? 503 : res.status;
    // A Response with a body is a RangeError for these statuses.
    if (status === 204 || status === 205 || status === 304) return new Response(null, { status });
    // An unreachable engine has no data, only an error text the caller still needs.
    const payload = res.data === null || res.data === undefined ? (res.error ? { error: res.error } : null) : res.data;
    return new Response(JSON.stringify(payload), { status, headers: { 'Content-Type': 'application/json' } });
  }) as typeof fetch;
  return { clip, live, liveFetch };
}

type Bridge = { engineRequest?: EngineRequestFn };
const bridge = (): Bridge => (globalThis as unknown as { streamApp?: Bridge }).streamApp ?? {};

const unavailable: EngineRequestFn = async () => ({ ok: false, status: 0, data: null, error: 'unreachable' });
const clients = createEngineClients((req) => (bridge().engineRequest ?? unavailable)(req));

export const clip = clients.clip;
export const live = clients.live;
export const liveFetch = clients.liveFetch;
