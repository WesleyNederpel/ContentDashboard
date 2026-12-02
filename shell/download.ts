import { get as nodeHttpsGet } from 'node:https';
import { createWriteStream, mkdirSync, renameSync, rmSync } from 'node:fs';
import { dirname } from 'node:path';
import { Transform, type Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';

/** The only hosts a setup download may touch, on the first URL and on every redirect. */
export const ALLOWED_HOSTS: ReadonlySet<string> = new Set([
  'github.com',
  'api.github.com',
  'objects.githubusercontent.com',
  'release-assets.githubusercontent.com',
  'huggingface.co',
  'cdn-lfs.huggingface.co',
  'cdn-lfs.hf.co',
  'cas-bridge.xethub.hf.co',
]);

const MAX_REDIRECTS = 5;
const JSON_MAX_BYTES = 1024 * 1024;
const IDLE_TIMEOUT_MS = 60_000;
const USER_AGENT = 'stream-app';

export type HttpsResponse = { statusCode: number; headers: { location?: string }; body: Readable };
export type HttpsGet = (url: string, headers: Record<string, string>) => Promise<HttpsResponse>;

/** node:https GET; a connection silent for 60 s is destroyed (so a stalled body errors instead of hanging). */
export const httpsGet: HttpsGet = (url, headers) =>
  new Promise((resolve, reject) => {
    const req = nodeHttpsGet(url, { headers }, (res) => {
      resolve({ statusCode: res.statusCode ?? 0, headers: { ...(res.headers.location ? { location: res.headers.location } : {}) }, body: res });
    });
    req.setTimeout(IDLE_TIMEOUT_MS, () => req.destroy(new Error('timed out')));
    req.on('error', reject);
  });

export function isAllowedUrl(url: string): boolean {
  try {
    const u = new URL(url);
    return u.protocol === 'https:' && ALLOWED_HOSTS.has(u.hostname);
  } catch {
    return false;
  }
}

/** GETs `url`, following up to 5 redirects that all stay on the allowlist; resolves with the 200 answer. */
async function openAllowed(url: string, get: HttpsGet, headers: Record<string, string>): Promise<HttpsResponse> {
  if (!isAllowedUrl(url)) throw new Error(`refused url: ${url}`);
  let current = url;
  for (let hop = 0; ; hop++) {
    const res = await get(current, { 'User-Agent': USER_AGENT, ...headers });
    if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
      res.body.resume(); // drain and drop the redirect body
      if (hop >= MAX_REDIRECTS) throw new Error('too many redirects');
      let next: string;
      try {
        next = new URL(res.headers.location, current).toString();
      } catch {
        throw new Error('refused redirect: bad location');
      }
      if (!isAllowedUrl(next)) throw new Error(`refused redirect: ${new URL(next).host}`);
      current = next;
      continue;
    }
    if (res.statusCode !== 200) {
      res.body.resume();
      throw new Error(`HTTP ${res.statusCode}`);
    }
    return res;
  }
}

/** A small JSON answer (at most 1 MB) from an allowlisted URL. */
export async function fetchJson(url: string, opts: { get: HttpsGet; headers?: Record<string, string> }): Promise<unknown> {
  const res = await openAllowed(url, opts.get, opts.headers ?? {});
  const chunks: Buffer[] = [];
  let total = 0;
  for await (const chunk of res.body) {
    total += (chunk as Buffer).length;
    if (total > JSON_MAX_BYTES) {
      res.body.destroy();
      throw new Error('answer too large');
    }
    chunks.push(chunk as Buffer);
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

/**
 * Downloads `url` (allowlisted, HTTPS, redirects checked) to `<to>.part`, checks `size` when given, then renames it over
 * `to`. On any failure the .part is removed and an existing file at `to` stays as it was.
 */
export async function downloadFile(
  url: string,
  to: string,
  opts: { size?: number; get: HttpsGet; onProgress?(done: number, total: number | null): void },
): Promise<void> {
  const part = `${to}.part`;
  const res = await openAllowed(url, opts.get, {});
  let done = 0;
  const counter = new Transform({
    transform(chunk: Buffer, _enc, cb) {
      done += chunk.length;
      opts.onProgress?.(done, opts.size ?? null);
      cb(null, chunk);
    },
  });
  try {
    mkdirSync(dirname(to), { recursive: true });
    await pipeline(res.body, counter, createWriteStream(part));
    if (opts.size !== undefined && done !== opts.size) throw new Error(`wrong size: ${done} bytes, expected ${opts.size}`);
    renameSync(part, to);
  } catch (err) {
    res.body.destroy();
    rmSync(part, { force: true });
    throw err;
  }
}
