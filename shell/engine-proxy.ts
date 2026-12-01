import { request } from 'node:http';

export type EngineName = 'live' | 'clip';
export type ProxyRequest = { engine: EngineName; method: 'GET' | 'POST' | 'PUT' | 'DELETE'; path: string; body?: unknown };
export type ProxyResponse = { ok: boolean; status: number; data: unknown; error?: string };
export type HttpOpts = { hostname: string; port: number; method: string; path: string; headers: Record<string, string> };
export type ProxyDeps = { send(opts: HttpOpts, body?: string): Promise<{ status: number; contentType: string; text: string }> };

export const REQUEST_TIMEOUT_MS = 15_000;
export const MAX_RESPONSE_BYTES = 10 * 1024 * 1024;

const TARGETS: Record<EngineName, { hostname: string; port: number }> = {
  live: { hostname: '127.0.0.1', port: 4790 },
  clip: { hostname: 'localhost', port: 8765 },
};

// Only what a normal /api/ URL needs: no whitespace, control characters or backslashes.
const SAFE_PATH = /^\/api\/[A-Za-z0-9._~!$&'()*+,;=:@%/?-]*$/;

/** Only `/api/...` of the engine itself: no scheme, no `//`, no dot segments (also percent-encoded), no control characters. */
export function isAllowedPath(path: unknown): path is string {
  if (typeof path !== 'string' || !SAFE_PATH.test(path)) return false;
  const pathname = path.split('?')[0]!;
  if (pathname.includes('//')) return false;
  return pathname.split('/').every((seg, i) => {
    if (i === 0) return seg === '';
    let decoded: string;
    try {
      decoded = decodeURIComponent(seg);
    } catch {
      return false;
    }
    return decoded !== '.' && decoded !== '..' && !decoded.includes('/') && !decoded.includes('\\');
  });
}

function headersFor(engine: EngineName, hasBody: boolean): Record<string, string> {
  const { hostname, port } = TARGETS[engine];
  const host = `${hostname}:${port}`;
  const h: Record<string, string> = { Host: host, Accept: 'application/json' };
  if (engine === 'clip') h['X-ClipEditor'] = '1';
  else h['Origin'] = `http://${host}`;
  if (hasBody) h['Content-Type'] = 'application/json';
  return h;
}

/** Only the app's own top-level page may call the main process (not a panel or other frame). */
export function isMainFrame(senderFrame: unknown, mainFrame: unknown): boolean {
  return senderFrame != null && senderFrame === mainFrame;
}

export const BAD_SENDER: ProxyResponse = { ok: false, status: 400, data: null, error: 'bad sender' };

export async function proxyRequest(req: ProxyRequest, deps: ProxyDeps): Promise<ProxyResponse> {
  if (!isAllowedPath(req.path)) return { ok: false, status: 400, data: null, error: 'path not allowed' };
  const target = TARGETS[req.engine];
  const hasBody = req.method !== 'GET' && req.body !== undefined;
  const body = hasBody ? JSON.stringify(req.body) : undefined;
  try {
    const answer = await deps.send(
      { hostname: target.hostname, port: target.port, method: req.method, path: req.path, headers: headersFor(req.engine, hasBody) },
      body,
    );
    let data: unknown;
    if (answer.contentType.includes('json')) {
      try {
        data = JSON.parse(answer.text);
      } catch {
        data = { error: answer.text };
      }
    } else {
      data = { error: answer.text };
    }
    const ok = answer.status >= 200 && answer.status < 300;
    const res: ProxyResponse = { ok, status: answer.status, data };
    if (!ok) {
      const e = (data as { error?: unknown } | null)?.error;
      res.error = typeof e === 'string' && e !== '' ? e : `HTTP ${answer.status}`;
    }
    return res;
  } catch {
    return { ok: false, status: 0, data: null, error: 'unreachable' };
  }
}

/** The real transport: one request, no keep-alive, 15 s timeout, 10 MB cap. */
export function send(opts: HttpOpts, body?: string): Promise<{ status: number; contentType: string; text: string }> {
  return new Promise((resolve, reject) => {
    const headers = { ...opts.headers };
    if (body !== undefined) headers['Content-Length'] = String(Buffer.byteLength(body));
    const req = request({ ...opts, headers, agent: false, timeout: REQUEST_TIMEOUT_MS }, (res) => {
      const chunks: Buffer[] = [];
      let size = 0;
      res.on('data', (c: Buffer) => {
        size += c.length;
        if (size > MAX_RESPONSE_BYTES) req.destroy(new Error('response too large'));
        else chunks.push(c);
      });
      res.on('end', () =>
        resolve({ status: res.statusCode ?? 0, contentType: String(res.headers['content-type'] ?? ''), text: Buffer.concat(chunks).toString('utf8') }),
      );
      res.on('error', reject);
    });
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    if (body !== undefined) req.write(body);
    req.end();
  });
}

const METHODS = new Set(['GET', 'POST', 'PUT', 'DELETE']);

/** Anything from the renderer is untrusted: a malformed request becomes one the path check refuses with a 400. */
export function validated(raw: unknown): ProxyRequest {
  const r = raw as Partial<ProxyRequest> | null;
  if (!r || typeof r !== 'object' || (r.engine !== 'live' && r.engine !== 'clip') || typeof r.method !== 'string' || !METHODS.has(r.method) || typeof r.path !== 'string') {
    return { engine: 'live', method: 'GET', path: '' };
  }
  return { engine: r.engine, method: r.method as ProxyRequest['method'], path: r.path, body: r.body };
}
