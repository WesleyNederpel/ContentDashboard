export class ApiError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ApiError';
  }
}

export const UNREACHABLE = 'The live engine is not reachable.';

type Transport = { fetch: typeof fetch; base: string };

/** Default: the page's own fetch with relative paths, which is what /paneel needs. */
let transport: Transport = { fetch: (input, init) => globalThis.fetch(input, init), base: '' };

/** An absolute-or-relative URL for a path on the live engine (iframes need it; fetches get it from the helpers). */
export function apiUrl(path: string): string {
  return transport.base + path;
}

/** Where requests go: the app's Live screen sends them through the engine proxy to an absolute base. */
export function setTransport(t: Transport): void {
  transport = t;
}

/**
 * Most API answers are JSON, but the Origin gate and some 404/405s answer text/plain.
 * A body that is not JSON becomes `{ error: text }` (or `null` when empty), so callers can
 * always read `data.error` without a try/catch.
 */
async function readBody(res: Response): Promise<unknown> {
  const text = await res.text();
  if (text === '') return null;
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return { error: text };
  }
  // The app's engine proxy reports an engine that cannot be reached as 'unreachable'.
  if (typeof data === 'object' && data !== null && (data as { error?: unknown }).error === 'unreachable') return { error: UNREACHABLE };
  return data;
}

function errorText(data: unknown, status: number): string {
  if (typeof data === 'object' && data !== null) {
    const e = (data as { error?: unknown }).error;
    if (typeof e === 'string' && e !== '') return e;
  }
  return `Something went wrong (${status}).`;
}

/** GET a JSON endpoint. Throws ApiError when the app is unreachable or answers a non-2xx status. */
export async function getJson<T>(path: string, fetchImpl: typeof fetch = (i, n) => transport.fetch(i, n)): Promise<T> {
  let res: Response;
  try {
    res = await fetchImpl(transport.base + path, { headers: { accept: 'application/json' } });
  } catch {
    throw new ApiError(UNREACHABLE);
  }
  const data = await readBody(res).catch(() => null);
  if (!res.ok) throw new ApiError(errorText(data, res.status));
  return data as T;
}

/**
 * PUT/POST/DELETE JSON. Non-2xx answers do not throw: the caller gets `{ status, data }` (validation
 * errors come back as `{ errors }`). Only a network failure throws ApiError.
 */
export async function sendJson<T>(
  method: 'PUT' | 'POST' | 'DELETE',
  path: string,
  body?: unknown,
  fetchImpl: typeof fetch = (i, n) => transport.fetch(i, n),
): Promise<{ status: number; data: T }> {
  const headers: Record<string, string> = { accept: 'application/json' };
  const init: RequestInit = { method, headers };
  if (body !== undefined) {
    headers['content-type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let res: Response;
  try {
    res = await fetchImpl(transport.base + path, init);
  } catch {
    throw new ApiError(UNREACHABLE);
  }
  const data = (await readBody(res).catch(() => null)) as T;
  return { status: res.status, data };
}
